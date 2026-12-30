import asyncio
import multiprocessing
import queue
from datetime import datetime
from typing import cast

import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from common.id import new_uuid
from config import QueryProxyConfig
from model import (
    BROWSER_ACTION_TIMEOUT_S,
    VERSION,
    BrowserAction,
    BrowserActionRequest,
    BrowserActionResponse,
    QueryExternalLLMRequest,
    QueryExternalLLMResponse,
    SearchInternetRequest,
)

# longer than the browser takes to give up, so that its own error arrives
RESPONSE_TIMEOUT_S: float = BROWSER_ACTION_TIMEOUT_S + 10

# requests that are waiting for the browser, by uuid
WAITING: dict[str, asyncio.Future[BrowserActionResponse]] = {}


def pass_on_available_browser_action_responses(browser_action_rsp_q: multiprocessing.Queue):

    while True:
        try:
            browser_rsp: BrowserActionResponse = browser_action_rsp_q.get_nowait()
        except queue.Empty:
            return
        # nobody waits any more for one that comes too late
        waiting = WAITING.get(browser_rsp.uuid)
        if waiting is not None and not waiting.done():
            waiting.set_result(browser_rsp)


async def get_browser_action_response(
    browser_action_rsp_q: multiprocessing.Queue,
    uuid: str,
) -> BrowserActionResponse:

    waiting = WAITING[uuid] = asyncio.get_running_loop().create_future()
    try:
        async with asyncio.timeout(RESPONSE_TIMEOUT_S):
            while not waiting.done():
                pass_on_available_browser_action_responses(browser_action_rsp_q)
                await asyncio.sleep(0.1)
            return waiting.result()
    finally:
        del WAITING[uuid]


def register_routes(app, browser_action_rq_q: multiprocessing.Queue, browser_action_rsp_q: multiprocessing.Queue):

    @app.get("/")
    async def root():
        now: datetime = datetime.now()
        FORMAT_STRING: str = "%Y-%m-%d %H:%M:%S"
        timestamp: str = now.strftime(FORMAT_STRING)
        return {"message": f"query-proxy {VERSION} {timestamp}"}

    async def execute_browser_action(action: BrowserAction, rq: BaseModel) -> BaseModel:

        internal_uuid = new_uuid()

        browser_rq: BrowserActionRequest = BrowserActionRequest(uuid=internal_uuid, action=action, request=rq)
        browser_action_rq_q.put(browser_rq)
        try:
            browser_rsp: BrowserActionResponse = await get_browser_action_response(
                browser_action_rsp_q, browser_rq.uuid
            )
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

    app = FastAPI()
    register_routes(app, browser_action_rq_q, browser_action_rsp_q)
    uvicorn.run(app, host=config.server.host, port=config.server.port)
