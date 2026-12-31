import asyncio
import queue
import socket
import threading
import time

import pytest
import requests
import uvicorn
from fastapi import FastAPI
from playwright.async_api import Error as PlaywrightError

import browser
import browser_queue
import server
from browser_queue import BrowserQueue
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


class FakePage:
    def __init__(self):
        self.closed = 0

    async def close(self):
        self.closed += 1


class FailingPage(FakePage):
    async def goto(self, url: str):
        raise RuntimeError("no connection")


class HangingPage(FakePage):
    async def goto(self, url: str):
        await asyncio.sleep(60)


class FakeContext:
    """a browser that has only this page"""

    def __init__(self, page: FakePage):
        self.page = page

    async def new_page(self) -> FakePage:
        return self.page


@pytest.mark.asyncio
async def test_a_failed_query_is_an_error_and_not_an_answer():
    page = FailingPage()
    rsp = await browser.handle_browser_action_request(FakeContext(page), query_request())
    assert (rsp.uuid, rsp.response, rsp.error) == ("inner", None, "no connection")
    assert page.closed == 1


@pytest.mark.asyncio
async def test_a_query_that_hangs_is_given_up(monkeypatch):
    monkeypatch.setattr(browser, "BROWSER_ACTION_TIMEOUT_S", 0.05)
    page = HangingPage()
    rsp = await browser.handle_browser_action_request(FakeContext(page), query_request())
    assert rsp.response is None
    assert rsp.error == "no answer within 0.05 seconds"
    assert page.closed == 1


@pytest.mark.asyncio
async def test_the_page_is_closed_after_an_answer(monkeypatch):
    page = FakePage()

    async def answer(asked: FakePage, query: str) -> str:
        assert (asked, asked.closed, query) == (page, 0, "why?")
        return "because"

    monkeypatch.setattr(browser, "query_external_llm", answer)
    rsp = await browser.handle_browser_action_request(FakeContext(page), query_request())
    assert rsp.response == QueryExternalLLMResponse(uuid="outer", answer="because")
    assert page.closed == 1


@pytest.mark.asyncio
async def test_an_answer_is_kept_if_its_page_does_not_close(monkeypatch):
    class StuckPage(FakePage):
        async def close(self):
            await asyncio.sleep(60)

    async def answer(page: FakePage, query: str) -> str:
        return "because"

    monkeypatch.setattr(browser, "query_external_llm", answer)
    monkeypatch.setattr(browser, "CLOSE_TIMEOUT_S", 0.05)
    rsp = await browser.handle_browser_action_request(FakeContext(StuckPage()), query_request())
    assert rsp.response == QueryExternalLLMResponse(uuid="outer", answer="because")


@pytest.fixture
def running_server():
    """the address of a server, and the queues to and from its browser"""
    rq_q, rsp_q = queue.Queue(), queue.Queue()
    app = FastAPI()
    server.register_routes(app, BrowserQueue(rq_q, rsp_q))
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
    monkeypatch.setattr(browser_queue, "RESPONSE_TIMEOUT_S", 0.3)
    address, _, _ = running_server
    assert ask(address).status_code == 504
    assert browser_queue.WAITING == {}
    assert requests.get(address, timeout=5).status_code == 200


class AnsweringPage:
    """goes on to the next state whenever it is asked whether it is busy"""

    def __init__(self, *states: dict[str, int] | None, closed: bool = False):
        self.states = [{}, *states]
        self.closed = closed

    def is_closed(self) -> bool:
        return self.closed

    def locator(self, selector: str):
        page = self
        part = "busy" if "aria-busy" in selector else "label" if "label" in selector else "answers"

        class Locator:
            async def count(self) -> int:
                if part == "busy":
                    page.states.pop(0)
                if page.states[0] is None:
                    raise PlaywrightError("the page has changed")
                return page.states[0].get(part, 0)

        return Locator()


async def wait_for(page: AnsweringPage):
    await asyncio.wait_for(browser.wait_for_answer(page), 5)


@pytest.mark.asyncio
async def test_an_answer_is_complete_when_the_page_is_not_busy():
    done = {"answers": 1, "label": 1}
    page = AnsweringPage({"busy": 1}, None, {}, {"answers": 1, "busy": 1}, done)
    await wait_for(page)
    assert page.states == [done]


@pytest.mark.asyncio
async def test_a_page_that_is_done_without_an_answer_is_an_error():
    with pytest.raises(RuntimeError, match="could not answer"):
        await wait_for(AnsweringPage({"busy": 1}, {"label": 1}))


@pytest.mark.asyncio
async def test_a_closed_page_is_noticed_at_once():
    with pytest.raises(PlaywrightError):
        await wait_for(AnsweringPage(None, closed=True))


def test_an_empty_query_is_refused(running_server):
    address, rq_q, _ = running_server
    rsp = requests.post(f"{address}/query-external-llm", json={"uuid": "1", "query": " \n"}, timeout=5)
    assert rsp.status_code == 422
    assert rq_q.empty()
