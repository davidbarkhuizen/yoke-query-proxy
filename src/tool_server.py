"""the interface that yoke has for all tool servers:
https://github.com/davidbarkhuizen/yoke/blob/main/docs/spec-tool-servers.md

it has a port of its own, on 127.0.0.1 whatever the settings say, and a secret. so nobody
else gets to it, also if the older interface is open to a network
"""

import asyncio
import contextlib
import hmac
import json
import os
import secrets
import socket
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from browser_queue import BrowserBusy, BrowserQueue
from model import VERSION, BrowserAction, QueryExternalLLMRequest, QueryExternalLLMResponse

NAME = "yoke-query-proxy"
TOOL = "query_external_llm"
PROVIDER = "brave.ai"

MOST_REQUEST = 1_000_000
MOST_QUESTION = 1_000
MOST_ANSWER = 1_000_000
MOST_DETAIL = 200

INFO: dict[str, Any] = {
    "interface": 1,
    "name": NAME,
    "version": VERSION,
    "boxes": [
        {
            "name": "external-llm",
            "purpose": "Ask another language model, online. It can search the web itself, and answers in its own words",
        }
    ],
    "tools": [
        {
            "name": TOOL,
            "box": "external-llm",
            "description": (
                "Put a question to another language model, online, which can search the web. Use it for facts that may "
                "have changed or that you are not sure of. It knows nothing of this dialog or the workspace, so ask a "
                "complete question. Never put code, names, paths or secrets of the user in it. The user sees each "
                "question first and may refuse it. Takes about 20 seconds. The answer can be wrong."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    # clients count the name of the argument too, so this is less than what is taken
                    "question": {
                        "type": "string",
                        "description": "One complete question, at most 900 characters",
                    }
                },
                "required": ["question"],
            },
            "uses": {"sends_to": PROVIDER, "returns": "stranger"},
            "seconds": int(BrowserQueue.LONGEST_S),
        }
    ],
    "problems": [],
}


class ToolError(Exception):
    """`message` is for the model, and `detail` only for the user"""

    def __init__(self, status: int, code: str, message: str, detail: str | None = None):
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
        self.detail = detail

    def answer(self) -> JSONResponse:
        error = {"code": self.code, "message": self.message}
        if self.detail:
            error["detail"] = self.detail
        return JSONResponse({"error": error}, self.status)


class Access:
    """goes before everything else, so that a stranger does not even learn which paths there are"""

    def __init__(self, app: Starlette, secret: str, port: int):
        self._app = app
        self._secret = f"Bearer {secret}".encode()
        self._hosts = {f"127.0.0.1:{port}".encode(), f"localhost:{port}".encode()}

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            return await self._app(scope, receive, send)
        if scope["type"] != "http":
            return None
        given: dict[bytes, list[bytes]] = {}
        for name, value in scope["headers"]:
            given.setdefault(name, []).append(value)
        hosts = given.get(b"host", [])
        authorization = given.get(b"authorization", [])
        # web pages, also with a name that was made to lead here
        if b"origin" in given or len(hosts) != 1 or hosts[0].lower() not in self._hosts:
            error = ToolError(403, "forbidden_origin", "this server is not for web pages")
            return await error.answer()(scope, receive, send)
        if len(authorization) != 1 or not hmac.compare_digest(authorization[0], self._secret):
            error = ToolError(401, "unauthorized", "the secret is missing or wrong")
            return await error.answer()(scope, receive, send)
        return await self._app(scope, receive, send)


def invalid(message: str) -> ToolError:
    return ToolError(400, "invalid_request", message)


async def read_question(request: Request) -> str:
    body = bytearray()
    async for piece in request.stream():
        body += piece
        if len(body) > MOST_REQUEST:
            raise ToolError(413, "too_large", f"a request can have {MOST_REQUEST} bytes")
    try:
        value = json.loads(body)
    except (ValueError, RecursionError):
        value = None
    if not isinstance(value, dict) or not {"arguments"} <= set(value) <= {"arguments", "email"}:
        raise invalid("the body must be a JSON object with arguments, and perhaps email")
    # nobody here needs it
    if not isinstance(value.get("email"), str | None):
        raise invalid("email must be text")
    arguments = value["arguments"]
    if not isinstance(arguments, dict) or set(arguments) != {"question"}:
        raise invalid("there must be one argument, question")
    question = arguments["question"]
    if not isinstance(question, str) or not question.strip():
        raise invalid("question must be text, and not empty")
    if len(question) > MOST_QUESTION:
        raise invalid(f"question can have {MOST_QUESTION} characters")
    return question


def detail_of(error: str | None) -> str:
    """what the browser says is long after its first line, and can have parts of the page and the question in it"""
    lines = (error or "").strip().splitlines()
    return lines[0][:MOST_DETAIL] if lines else "no reason was given"


async def ask(browser: BrowserQueue, question: str, begun: asyncio.Event) -> dict[str, Any]:
    request = QueryExternalLLMRequest(uuid="", query=question)
    try:
        response = await browser.execute_in_turn(BrowserAction.QUERY_EXTERNAL_LLM, request, begun)
    except BrowserBusy:
        raise ToolError(429, "busy", "other questions came first. Go on without it, or try again later")
    except TimeoutError:
        raise ToolError(504, "timeout", "the external model did not answer in time", "the browser did not respond")
    if not isinstance(response.response, QueryExternalLLMResponse):
        raise ToolError(502, "model_failed", "the external model failed", detail_of(response.error))
    answer = response.response.answer.strip()
    if not answer:
        detail = f"the page of {PROVIDER} may have changed"
        raise ToolError(502, "no_answer", "the external model gave no answer", detail)
    return {
        "text": answer[:MOST_ANSWER],
        "source": PROVIDER,
        "notes": ["this is the answer of another model, and may be wrong"],
    }


# questions that go on though nobody waits for them
ABANDONED: set[asyncio.Task[dict[str, Any]]] = set()


async def ask_unless_gone(request: Request, browser: BrowserQueue, question: str) -> dict[str, Any]:
    """if the client has gone, a question that waits for its turn is never asked"""

    async def gone():
        while (await request.receive())["type"] != "http.disconnect":
            pass

    begun = asyncio.Event()
    asking = asyncio.create_task(ask(browser, question, begun))
    leaving = asyncio.create_task(gone())
    try:
        await asyncio.wait([asking, leaving], return_when=asyncio.FIRST_COMPLETED)
        if asking.done():
            return asking.result()
        raise ClientDisconnect
    finally:
        leaving.cancel()
        if not asking.done():
            if begun.is_set():
                # the browser cannot be stopped, and the next one has to wait for it
                ABANDONED.add(asking)
                asking.add_done_callback(forget)
            else:
                asking.cancel()


def forget(asking: asyncio.Task[dict[str, Any]]) -> None:
    ABANDONED.discard(asking)
    if not asking.cancelled():
        # otherwise python complains that nobody has looked
        asking.exception()


def make_app(secret: str, port: int, browser: BrowserQueue) -> Access:

    async def info(request: Request) -> JSONResponse:
        return JSONResponse(INFO)

    async def call(request: Request) -> JSONResponse:
        start = time.monotonic()
        try:
            if request.path_params["tool"] != TOOL:
                raise ToolError(404, "no_such_tool", "there is no such tool")
            question = await read_question(request)
            answer, code = JSONResponse(await ask_unless_gone(request, browser, question)), "ok"
        except ToolError as error:
            answer, code = error.answer(), error.code
        except ClientDisconnect:
            answer, code = JSONResponse(None, 499), "stopped"
        except Exception as error:
            # what it says can have a question or an answer in it
            print(f"{type(error).__name__} in the tool server")
            answer, code = ToolError(500, "internal", "the tool failed").answer(), "internal"
        print(f"tool server: {code}, {time.monotonic() - start:.1f} s")
        return answer

    async def nothing(request: Request, _: Exception) -> JSONResponse:
        return ToolError(404, "not_found", "there is nothing here").answer()

    async def wrong_method(request: Request, _: Exception) -> JSONResponse:
        return ToolError(405, "wrong_method", "not with this method").answer()

    routes = [
        Route("/v1/info", info, methods=["GET"]),
        Route("/v1/tools/{tool}", call, methods=["POST"]),
    ]
    app = Starlette(routes=routes, exception_handlers={404: nothing, 405: wrong_method})
    app.router.redirect_slashes = False
    return Access(app, secret, port)


class CannotAnnounce(Exception):
    """yoke could not find this server"""


def announcement_folder() -> Path:
    """where clients look for servers. only for the user"""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime:
        raise CannotAnnounce("XDG_RUNTIME_DIR is not set")
    path = Path(runtime) / "tool-servers"
    try:
        path.mkdir(mode=0o700, exist_ok=True)
        found = path.lstat()
    except OSError as error:
        raise CannotAnnounce(f"{path} cannot be used: {error.strerror}") from error
    if path.is_symlink() or not path.is_dir() or found.st_uid != os.getuid():
        raise CannotAnnounce(f"{path} is not a folder of yours")
    if found.st_mode & 0o077:
        raise CannotAnnounce(f"others can use {path}: chmod 700 it")
    return path


@contextlib.contextmanager
def announced(browser: BrowserQueue) -> Iterator[tuple[Access, socket.socket]]:
    """an app, and where it is to listen. clients are told until the end"""
    folder = announcement_folder()
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port: int = listener.getsockname()[1]
        secret = secrets.token_hex(32)
        text = json.dumps(
            {"interface": INFO["interface"], "name": NAME, "address": f"http://127.0.0.1:{port}", "secret": secret}
        )
        target = folder / f"{NAME}.json"
        try:
            write_whole(target, text)
        except OSError as error:
            raise CannotAnnounce(f"{target} cannot be written: {error.strerror}") from error
        try:
            yield make_app(secret, port, browser), listener
        finally:
            with contextlib.suppress(OSError):
                # another one may have been started meanwhile
                if target.read_text() == text:
                    target.unlink()


def write_whole(target: Path, text: str) -> None:
    # mkstemp gives mode 0600
    handle, name = tempfile.mkstemp(dir=target.parent, prefix=".new-")
    try:
        with os.fdopen(handle, "w") as file:
            file.write(text)
        os.replace(name, target)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise
