import asyncio
import multiprocessing
import queue

from pydantic import BaseModel

from common.id import new_uuid
from model import BROWSER_ACTION_TIMEOUT_S, BrowserAction, BrowserActionRequest, BrowserActionResponse

# longer than the browser takes to give up, so that its own error arrives
RESPONSE_TIMEOUT_S: float = BROWSER_ACTION_TIMEOUT_S + 10

# requests that are waiting for the browser, by uuid
WAITING: dict[str, asyncio.Future[BrowserActionResponse]] = {}


class BrowserBusy(Exception):
    """other requests took too long"""


class BrowserQueue:
    """gives requests to the browser, one at a time, and waits for what comes back"""

    # the longest that execute_in_turn takes: for its turn, and for the browser
    LONGEST_S: float = 2 * RESPONSE_TIMEOUT_S

    def __init__(self, browser_action_rq_q: multiprocessing.Queue, browser_action_rsp_q: multiprocessing.Queue):
        self._rq_q = browser_action_rq_q
        self._rsp_q = browser_action_rsp_q
        self._turn = asyncio.Lock()

    async def execute(self, action: BrowserAction, rq: BaseModel) -> BrowserActionResponse:
        """TimeoutError if there is no response in time. waiting for others counts"""
        async with asyncio.timeout(RESPONSE_TIMEOUT_S):
            async with self._turn:
                return await self._execute(action, rq)

    async def execute_in_turn(self, action: BrowserAction, rq: BaseModel, begun: asyncio.Event) -> BrowserActionResponse:
        """the same, but the time begins with its turn. until `begun`, nothing has gone anywhere"""
        try:
            async with asyncio.timeout(RESPONSE_TIMEOUT_S):
                await self._turn.acquire()
        except TimeoutError:
            raise BrowserBusy
        try:
            begun.set()
            async with asyncio.timeout(RESPONSE_TIMEOUT_S):
                return await self._execute(action, rq)
        finally:
            self._turn.release()

    async def _execute(self, action: BrowserAction, rq: BaseModel) -> BrowserActionResponse:
        uuid = new_uuid()
        waiting = WAITING[uuid] = asyncio.get_running_loop().create_future()
        try:
            self._rq_q.put(BrowserActionRequest(uuid=uuid, action=action, request=rq))
            while not waiting.done():
                self._pass_on_available_responses()
                await asyncio.sleep(0.1)
            return waiting.result()
        finally:
            del WAITING[uuid]

    def _pass_on_available_responses(self) -> None:
        while True:
            try:
                browser_rsp: BrowserActionResponse = self._rsp_q.get_nowait()
            except queue.Empty:
                return
            # nobody waits any more for one that comes too late
            waiting = WAITING.get(browser_rsp.uuid)
            if waiting is not None and not waiting.done():
                waiting.set_result(browser_rsp)
