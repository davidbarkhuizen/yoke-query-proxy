import asyncio
import queue
import socket
import threading
import time

import pytest
import requests
import uvicorn
from fastapi import FastAPI

import browser
import server
from config import QueryProxyConfig
from model import (
    BrowserAction,
    BrowserActionRequest,
    BrowserActionResponse,
    QueryExternalLLMRequest,
    QueryExternalLLMResponse,
)

pytest_plugins = ("pytest_asyncio",)


def test_the_server_is_only_for_this_computer_by_default():
    assert QueryProxyConfig().server.host == "127.0.0.1"


def query_request() -> BrowserActionRequest:
    return BrowserActionRequest(
        uuid="inner",
        action=BrowserAction.QUERY_EXTERNAL_LLM,
        request=QueryExternalLLMRequest(uuid="outer", query="why?"),
    )


class FailingPage:
    async def goto(self, url: str):
        raise RuntimeError("no connection")


class HangingPage:
    async def goto(self, url: str):
        await asyncio.sleep(60)


@pytest.mark.asyncio
async def test_a_failed_query_is_an_error_and_not_an_answer():
    rsp = await browser.handle_browser_action_request(FailingPage(), query_request())
    assert (rsp.uuid, rsp.response, rsp.error) == ("inner", None, "no connection")


@pytest.mark.asyncio
async def test_a_query_that_hangs_is_given_up(monkeypatch):
    monkeypatch.setattr(browser, "BROWSER_ACTION_TIMEOUT_S", 0.05)
    rsp = await browser.handle_browser_action_request(HangingPage(), query_request())
    assert rsp.response is None
    assert rsp.error == "no answer within 0.05 seconds"


@pytest.fixture
def running_server():
    """the address of a server, and the queues to and from its browser"""
    rq_q, rsp_q = queue.Queue(), queue.Queue()
    app = FastAPI()
    server.register_routes(app, rq_q, rsp_q)
    listener = socket.create_server(("127.0.0.1", 0))
    uvicorn_server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=uvicorn_server.run, kwargs={"sockets": [listener]})
    thread.start()
    while not uvicorn_server.started:
        time.sleep(0.01)
    yield f"http://127.0.0.1:{listener.getsockname()[1]}", rq_q, rsp_q
    uvicorn_server.should_exit = True
    thread.join()


def ask(address: str) -> requests.Response:
    return requests.post(f"{address}/query-external-llm", json={"uuid": "1", "query": "why?"}, timeout=5)


def test_searching_says_that_it_is_missing_and_the_server_goes_on(running_server):
    address, rq_q, _ = running_server
    rsp = requests.post(f"{address}/search-internet", json={"uuid": "1", "search_expression": "x"}, timeout=5)
    assert rsp.status_code == 501
    assert rq_q.empty()
    assert requests.get(address, timeout=5).status_code == 200


def test_the_server_answers_others_while_the_browser_works(running_server):
    address, rq_q, rsp_q = running_server
    answers: list[requests.Response] = []
    asking = threading.Thread(target=lambda: answers.append(ask(address)))
    asking.start()
    rq = rq_q.get(timeout=5)
    assert requests.get(address, timeout=2).status_code == 200
    rsp_q.put(BrowserActionResponse(uuid=rq.uuid, response=QueryExternalLLMResponse(uuid="1", answer="because")))
    asking.join()
    assert answers[0].json() == {"uuid": "1", "answer": "because"}


def test_an_error_in_the_browser_reaches_the_user(running_server):
    address, rq_q, rsp_q = running_server

    def fail():
        rsp_q.put(BrowserActionResponse(uuid=rq_q.get(timeout=5).uuid, error="no connection"))

    threading.Thread(target=fail).start()
    rsp = ask(address)
    assert (rsp.status_code, rsp.json()) == (502, {"detail": "no connection"})


def test_a_browser_that_has_gone_does_not_block_the_server(running_server, monkeypatch):
    monkeypatch.setattr(server, "RESPONSE_TIMEOUT_S", 0.3)
    address, _, _ = running_server
    assert ask(address).status_code == 504
    assert server.WAITING == {}
    assert requests.get(address, timeout=5).status_code == 200
