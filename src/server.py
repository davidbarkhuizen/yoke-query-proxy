import asyncio
import contextlib
import multiprocessing
import signal
import sys
from datetime import datetime
from typing import cast

import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

import tool_server
from browser_queue import BrowserQueue
from config import QueryProxyConfig
from model import (
    VERSION,
    BrowserAction,
    QueryExternalLLMRequest,
    QueryExternalLLMResponse,
    SearchInternetRequest,
)


# the interface for other programs, and for yoke up to 0.6
#
def register_routes(app: FastAPI, browser: BrowserQueue):

    @app.get("/")
    async def root():
        now: datetime = datetime.now()
        FORMAT_STRING: str = "%Y-%m-%d %H:%M:%S"
        timestamp: str = now.strftime(FORMAT_STRING)
        return {"message": f"query-proxy {VERSION} {timestamp}"}

    async def execute_browser_action(action: BrowserAction, rq: BaseModel) -> BaseModel:

        try:
            browser_rsp = await browser.execute(action, rq)
        except TimeoutError:
            raise HTTPException(status_code=504, detail="the browser did not respond")
        if browser_rsp.response is None:
            raise HTTPException(status_code=502, detail=browser_rsp.error)
        return browser_rsp.response

    @app.post("/query-external-llm")
    async def query(rq: QueryExternalLLMRequest):
        return cast(QueryExternalLLMResponse, await execute_browser_action(BrowserAction.QUERY_EXTERNAL_LLM, rq))

    @app.post("/search-internet")
    async def search_internet(rq: SearchInternetRequest):
        # browser.search_internet finds nothing yet, which must not look like a search without results
        raise HTTPException(status_code=501, detail="searching the internet is not implemented yet")


def server_task(
    config: QueryProxyConfig, browser_action_rq_q: multiprocessing.Queue, browser_action_rsp_q: multiprocessing.Queue
):

    # uvicorn ends by sending itself the signal again. without this, that would leave the file for yoke
    for end in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(end, lambda *_: sys.exit(0))

    browser = BrowserQueue(browser_action_rq_q, browser_action_rsp_q)
    app = FastAPI()
    register_routes(app, browser)
    old_config = uvicorn.Config(app, host=config.server.host, port=config.server.port)
    # ends here if another copy has the port, so that yoke goes on finding that one
    old_socket = old_config.bind_socket()

    async def serve(*servers: tuple[uvicorn.Config, object]):
        await asyncio.gather(*(uvicorn.Server(config).serve(sockets=[where]) for config, where in servers))

    with contextlib.ExitStack() as announcement:
        servers = [(old_config, old_socket)]
        try:
            tool_app, tool_socket = announcement.enter_context(tool_server.announced(browser))
        except tool_server.CannotAnnounce as error:
            print(f"yoke cannot find this server: {error}")
        else:
            tool_config = uvicorn.Config(
                tool_app,
                log_level="warning",
                access_log=False,
                server_header=False,
                ws="none",
                timeout_graceful_shutdown=2,
            )
            servers.append((tool_config, tool_socket))
            print("yoke can find this server")
        asyncio.run(serve(*servers))
