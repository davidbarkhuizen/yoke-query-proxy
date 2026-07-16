import multiprocessing
import queue
from datetime import datetime
from time import sleep
from typing import cast

import uvicorn
from fastapi import FastAPI
from pydantic import BaseModel

from common.id import new_uuid
from config import QueryProxyConfig
from model import (
    VERSION,
    BrowserAction,
    BrowserActionRequest,
    BrowserActionResponse,
    QueryExternalLLMRequest,
    QueryExternalLLMResponse,
    SearchInternetRequest,
    SearchInternetResponse,
)

BROWSER_ACTION_RESPONSE_BUFFER: dict[str, BrowserActionResponse] = {}


async def return_matching_browser_response_from_buffer(uuid) -> BrowserActionResponse | None:
    global BROWSER_ACTION_RESPONSE_BUFFER

    existing_match = BROWSER_ACTION_RESPONSE_BUFFER.get(uuid, None)

    if existing_match is None:
        return None

    del BROWSER_ACTION_RESPONSE_BUFFER[uuid]
    return existing_match


async def buffer_available_browser_action_responses(browser_action_rsp_q: multiprocessing.Queue):
    global BROWSER_ACTION_RESPONSE_BUFFER

    while True:
        try:
            browser_rsp: BrowserActionResponse = browser_action_rsp_q.get_nowait()
            BROWSER_ACTION_RESPONSE_BUFFER[browser_rsp.uuid] = browser_rsp
            break
        except queue.Empty:
            break


async def get_browser_action_response(
    browser_action_rsp_q: multiprocessing.Queue,
    uuid: str,
) -> BrowserActionResponse:

    while True:
        await buffer_available_browser_action_responses(browser_action_rsp_q)
        rsp = await return_matching_browser_response_from_buffer(uuid)
        if rsp is not None:
            return rsp
        sleep(0.1)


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
        browser_rsp: BrowserActionResponse = await get_browser_action_response(browser_action_rsp_q, browser_rq.uuid)
        return browser_rsp.response

    @app.post("/query-external-llm")
    async def query(rq: QueryExternalLLMRequest):
        return cast(QueryExternalLLMResponse, await execute_browser_action(BrowserAction.QUERY_EXTERNAL_LLM, rq))

    @app.post("/search-internet")
    async def search_internet(rq: SearchInternetRequest):
        return cast(SearchInternetResponse, await execute_browser_action(BrowserAction.SEARCH_INTERNET, rq))


def server_task(
    config: QueryProxyConfig, browser_action_rq_q: multiprocessing.Queue, browser_action_rsp_q: multiprocessing.Queue
):

    app = FastAPI()
    register_routes(app, browser_action_rq_q, browser_action_rsp_q)
    uvicorn.run(app, host=config.server.host, port=config.server.port)
