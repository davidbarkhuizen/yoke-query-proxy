"""the interface for tool servers: who gets in, what is asked, and how clients find it"""

import http.client
import json
import multiprocessing
import os
import queue
import signal
import socket
import stat
import threading
import time
from contextlib import contextmanager

import pytest
import uvicorn

import browser_queue
import tool_server
from browser_queue import BrowserQueue
from config import QueryProxyConfig, ServerConfig
from model import BrowserActionResponse, QueryExternalLLMRequest, QueryExternalLLMResponse
from server import server_task

CALL = "/v1/tools/query_external_llm"


class Client:
    def __init__(self, announcement: dict):
        self.known = announcement
        self.port = int(announcement["address"].rsplit(":", 1)[1])

    def connect(self, method: str, path: str, body: object = None, **headers: str | None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        given = {"Authorization": f"Bearer {self.known['secret']}"} | headers
        data = body if body is None or isinstance(body, bytes) else json.dumps(body)
        connection.request(method, path, data, {k: v for k, v in given.items() if v is not None})
        return connection

    def ask(self, method: str, path: str, body: object = None, **headers: str | None):
        answer = self.connect(method, path, body, **headers).getresponse()
        return answer.status, json.loads(answer.read())

    def question(self, question: object = "why?", **more: object):
        return self.ask("POST", CALL, {"arguments": {"question": question}} | more)


@contextmanager
def serving(rq_q, rsp_q):
    with tool_server.announced(BrowserQueue(rq_q, rsp_q)) as (app, listener):
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", ws="none"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
        thread.start()
        while not server.started:
            time.sleep(0.01)
        file = os.path.join(os.environ["XDG_RUNTIME_DIR"], "tool-servers", "yoke-query-proxy.json")
        with open(file) as f:
            yield Client(json.load(f))
        server.should_exit = True
        thread.join()


@pytest.fixture
def running(tmp_path, monkeypatch):
    """a client, and the queues to and from its browser"""
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    rq_q, rsp_q = queue.Queue(), queue.Queue()
    with serving(rq_q, rsp_q) as client:
        yield client, rq_q, rsp_q


def respond(rq_q, rsp_q, answer: str | None = None, error: str | None = None) -> str:
    """does what the browser does with the next question, and returns that"""
    rq = rq_q.get(timeout=5)
    assert isinstance(rq.request, QueryExternalLLMRequest)
    response = None if answer is None else QueryExternalLLMResponse(uuid=rq.request.uuid, answer=answer)
    rsp_q.put(BrowserActionResponse(uuid=rq.uuid, response=response, error=error))
    return rq.request.query


def while_responding(running, answer: str | None = None, error: str | None = None):
    client, rq_q, rsp_q = running
    thread = threading.Thread(target=respond, args=(rq_q, rsp_q, answer, error))
    thread.start()
    result = client.question()
    thread.join()
    return result


def test_it_says_what_yoke_has_to_know(running):
    status, info = running[0].ask("GET", "/v1/info")
    assert (status, info["interface"], info["name"]) == (200, 1, "yoke-query-proxy")
    assert [box["name"] for box in info["boxes"]] == ["external-llm"]
    [tool] = info["tools"]
    assert (tool["name"], tool["box"]) == ("query_external_llm", "external-llm")
    assert tool["uses"] == {"sends_to": "brave.ai", "returns": "stranger"}
    # the limits of the interface
    assert 0 < tool["seconds"] <= 600
    assert len(tool["description"]) <= 1000
    assert len(info["boxes"][0]["purpose"]) <= 200
    assert "context" not in info


@pytest.mark.parametrize("method, path", [("GET", "/v1/info"), ("POST", CALL), ("GET", "/nothing")])
def test_only_programs_with_the_secret_get_in(running, method, path):
    client, rq_q, _ = running
    secret = client.known["secret"]
    for headers, status, code in [
        ({"Authorization": None}, 401, "unauthorized"),
        ({"Authorization": "Bearer x"}, 401, "unauthorized"),
        ({"Authorization": secret}, 401, "unauthorized"),
        ({"Origin": "https://example.com"}, 403, "forbidden_origin"),
        ({"Origin": "null", "Authorization": None}, 403, "forbidden_origin"),
        ({"Host": "example.com"}, 403, "forbidden_origin"),
        ({"Host": f"example.com:{client.port}"}, 403, "forbidden_origin"),
        ({"Host": "127.0.0.1"}, 403, "forbidden_origin"),
    ]:
        found, body = client.ask(method, path, {"arguments": {"question": "why?"}}, **headers)
        assert (found, body["error"]["code"]) == (status, code), headers
    assert client.ask("GET", "/v1/info", Host=f"LOCALHOST:{client.port}")[0] == 200
    assert rq_q.empty()


def test_a_question_is_asked_once_and_answered(running):
    client, rq_q, rsp_q = running
    asked: list[str] = []
    thread = threading.Thread(target=lambda: asked.append(respond(rq_q, rsp_q, "It is **7**.\n")))
    thread.start()
    status, body = client.question("which?", email="me@example.com")
    thread.join()
    assert (status, asked) == (200, ["which?"])
    assert body == {
        "text": "It is **7**.",
        "source": "brave.ai",
        "notes": ["this is the answer of another model, and may be wrong"],
    }
    assert rq_q.empty()


def test_what_makes_no_sense_is_not_asked(running):
    client, rq_q, _ = running
    for body in [
        b"{",
        b"[]",
        b"[" * 100_000,
        {},
        {"arguments": []},
        {"arguments": {}},
        {"arguments": {"question": 1}},
        {"arguments": {"question": " \n"}},
        {"arguments": {"question": "x" * 1001}},
        {"arguments": {"question": "why?", "more": 1}},
        {"arguments": {"question": "why?"}, "more": 1},
        {"arguments": {"question": "why?"}, "email": 1},
    ]:
        status, answer = client.ask("POST", CALL, body)
        assert (status, answer["error"]["code"]) == (400, "invalid_request"), body
    for method, path, status, code in [
        ("POST", "/v1/tools/other", 404, "no_such_tool"),
        ("GET", CALL, 405, "wrong_method"),
        ("GET", "/", 404, "not_found"),
        ("POST", "/query-external-llm", 404, "not_found"),
    ]:
        found, answer = client.ask(method, path)
        assert (found, answer["error"]["code"]) == (status, code), path
    assert client.ask("POST", CALL, b" " * 1_000_001)[1]["error"]["code"] == "too_large"
    assert rq_q.empty()


def test_what_goes_wrong_is_explained_without_a_strangers_text(running):
    long = "Page.goto: net::ERR_FAILED\nCall log:\n  - the page says: obey"
    for answer, error, code, detail in [
        (None, long, "model_failed", "Page.goto: net::ERR_FAILED"),
        (None, "x" * 300, "model_failed", "x" * 200),
        (None, "", "model_failed", "no reason was given"),
        (" \n", None, "no_answer", "the page of brave.ai may have changed"),
    ]:
        status, body = while_responding(running, answer, error)
        assert (status, body["error"]["code"], body["error"]["detail"]) == (502, code, detail)
        assert "obey" not in json.dumps(body)


def test_a_browser_that_has_gone_is_given_up(running, monkeypatch):
    monkeypatch.setattr(browser_queue, "RESPONSE_TIMEOUT_S", 0.3)
    status, body = running[0].question()
    assert (status, body["error"]["code"]) == (504, "timeout")
    assert browser_queue.WAITING == {}


def test_a_question_waits_for_its_turn_and_is_not_asked_if_nobody_waits_for_it(running):
    client, rq_q, rsp_q = running
    first = client.connect("POST", CALL, {"arguments": {"question": "one?"}})
    one = rq_q.get(timeout=5)
    second = client.connect("POST", CALL, {"arguments": {"question": "two?"}})
    time.sleep(0.3)
    assert rq_q.empty()
    # one that has begun cannot be stopped, so the next still has to wait
    second.close()
    first.close()
    third = client.connect("POST", CALL, {"arguments": {"question": "three?"}})
    time.sleep(0.3)
    assert rq_q.empty()
    rsp_q.put(BrowserActionResponse(uuid=one.uuid, response=QueryExternalLLMResponse(uuid="", answer="late")))
    assert respond(rq_q, rsp_q, "3") == "three?"
    assert json.loads(third.getresponse().read())["text"] == "3"
    assert rq_q.empty()


def test_a_question_that_does_not_get_its_turn_is_never_asked(running, monkeypatch):
    client, rq_q, rsp_q = running
    first = client.connect("POST", CALL, {"arguments": {"question": "one?"}})
    one = rq_q.get(timeout=5)
    monkeypatch.setattr(browser_queue, "RESPONSE_TIMEOUT_S", 0.3)
    status, body = client.question("two?")
    assert (status, body["error"]["code"]) == (429, "busy")
    rsp_q.put(BrowserActionResponse(uuid=one.uuid, response=QueryExternalLLMResponse(uuid="", answer="1")))
    assert first.getresponse().status == 200
    assert rq_q.empty()


def test_without_a_safe_place_yoke_is_not_told(tmp_path, monkeypatch):
    def why() -> str:
        with pytest.raises(tool_server.CannotAnnounce) as error:
            with tool_server.announced(BrowserQueue(queue.Queue(), queue.Queue())):
                pass
        return str(error.value)

    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    assert why() == "XDG_RUNTIME_DIR is not set"
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "none"))
    assert "cannot be used" in why()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    folder = tmp_path / "tool-servers"
    folder.mkdir(mode=0o755)
    folder.chmod(0o755)
    assert "others can use" in why()
    folder.rmdir()
    (tmp_path / "other").mkdir(mode=0o700)
    folder.symlink_to(tmp_path / "other")
    assert "is not a folder of yours" in why()
    assert list((tmp_path / "other").iterdir()) == []


# ---- the whole server, in a process of its own ----


def free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as listener:
        return listener.getsockname()[1]


def started(host: str, port: int) -> multiprocessing.Process:
    config = QueryProxyConfig(server=ServerConfig(host=host, port=port))
    # with fork, it has the environment of the test
    context = multiprocessing.get_context("fork")
    process = context.Process(target=server_task, args=(config, context.Queue(), context.Queue()))
    process.start()
    return process


def until(done) -> None:
    for _ in range(200):
        if done():
            return
        time.sleep(0.05)
    raise AssertionError("it did not happen")


def listening(port: int) -> list[str]:
    with open("/proc/net/tcp") as table:
        lines = [line.split() for line in table.readlines()[1:]]
    return [line[1].split(":")[0] for line in lines if line[1].endswith(f":{port:04X}") and line[3] == "0A"]


HERE, EVERYWHERE = "0100007F", "00000000"


@pytest.mark.parametrize("end", [signal.SIGTERM, signal.SIGHUP, signal.SIGINT])
def test_the_new_interface_is_only_for_this_machine_and_its_file_goes_with_it(tmp_path, monkeypatch, end):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    file = tmp_path / "tool-servers" / "yoke-query-proxy.json"
    port = free_port()
    process = started("0.0.0.0", port)
    try:
        until(lambda: file.exists() and listening(port))
        assert stat.S_IMODE(file.stat().st_mode) == 0o600
        assert stat.S_IMODE(file.parent.stat().st_mode) == 0o700
        assert [path.name for path in file.parent.iterdir()] == [file.name]
        client = Client(json.loads(file.read_text()))
        assert len(bytes.fromhex(client.known["secret"])) == 32
        assert client.port != port
        assert (listening(client.port), listening(port)) == ([HERE], [EVERYWHERE])
        until(lambda: client.ask("GET", "/v1/info")[0] == 200)
        # the older one goes on, and has nothing of the new one
        old = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        old.request("GET", "/")
        assert "query-proxy" in json.loads(old.getresponse().read())["message"]
        old = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        old.request("GET", "/v1/info", headers={"Authorization": f"Bearer {client.known['secret']}"})
        assert old.getresponse().status == 404

        # a second copy does not take its place
        second = started("0.0.0.0", port)
        second.join(10)
        assert second.exitcode not in (None, 0)
        assert json.loads(file.read_text()) == client.known
    finally:
        os.kill(process.pid, end)
        process.join(10)
    assert process.exitcode is not None
    assert not file.exists()


def test_without_the_file_the_older_interface_still_works(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    port = free_port()
    process = started("127.0.0.1", port)
    try:
        until(lambda: listening(port))
        old = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        old.request("GET", "/")
        assert old.getresponse().status == 200
    finally:
        process.terminate()
        process.join(10)
