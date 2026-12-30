import asyncio
import multiprocessing
import queue
import time
import traceback

from playwright.async_api import Browser, BrowserContext, Page, async_playwright
from playwright.async_api import Error as PlaywrightError

from brave.parse import extract_brave_ai_response_from_html
from model import (
    BROWSER_ACTION_TIMEOUT_S,
    BrowserAction,
    BrowserActionRequest,
    BrowserActionResponse,
    QueryExternalLLMRequest,
    QueryExternalLLMResponse,
    SearchInternetRequest,
    SearchInternetResponse,
)

ROOT_URL: str = "https://brave.ai"


async def query_external_llm(page: Page, query: str) -> str:

    await page.goto(ROOT_URL)

    query_textarea_id: str = "tap-input-field"
    query_textarea = page.locator("#" + f"{query_textarea_id}")
    await query_textarea.fill(query)

    button = page.locator("." + "tap-input-primary-button")
    await button.click()

    print("asking...")

    answered: bool = False
    start_time = time.time()
    while not answered:
        await asyncio.sleep(1)

        reasoning_label = page.locator("." + "reasoning-label")
        try:
            _ = await reasoning_label.is_visible(timeout=1000)
        except PlaywrightError:
            continue

        reasoning_label_count: int = await reasoning_label.count()
        if reasoning_label_count > 1:  # searching & answering
            continue
        reasoning_label_inner_text = await reasoning_label.inner_text()
        if reasoning_label_inner_text.strip().lower() in ["finished", "answered"]:
            answered = True

    end_time = time.time()
    duration_s: float = end_time - start_time

    print(f"answered in {duration_s} seconds")

    answered_content = page.locator("." + "ask-center-content")

    html_str: str = await answered_content.inner_html()

    return await extract_brave_ai_response_from_html(html_str)


async def search_internet(page: Page, search_expression: str) -> list[str]:
    return list()


async def intercept_and_abort_image_requests(route):
    if route.request.resource_type == "image":
        await route.abort()
    else:
        await route.continue_()


async def execute_browser_action(
    page: Page, rq: BrowserActionRequest
) -> QueryExternalLLMResponse | SearchInternetResponse:

    match rq.request:
        case QueryExternalLLMRequest() as query_rq:
            answer: str = await query_external_llm(page, query_rq.query)
            return QueryExternalLLMResponse(uuid=query_rq.uuid, answer=answer)
        case SearchInternetRequest() as search_rq:
            urls: list[str] = await search_internet(page, search_rq.search_expression)
            return SearchInternetResponse(uuid=search_rq.uuid, urls=urls)
        case _:
            raise TypeError(f"no request for {rq.action.value}")


# always gives a response, as the server waits for one
#
async def handle_browser_action_request(page: Page, rq: BrowserActionRequest) -> BrowserActionResponse:

    try:
        async with asyncio.timeout(BROWSER_ACTION_TIMEOUT_S):
            return BrowserActionResponse(uuid=rq.uuid, response=await execute_browser_action(page, rq))
    except TimeoutError:
        error = f"no answer within {BROWSER_ACTION_TIMEOUT_S} seconds"
    except Exception as e:
        traceback.print_exc()
        error = str(e) or type(e).__name__

    return BrowserActionResponse(uuid=rq.uuid, error=error)


# launch browser
# loop, wait for search query on query q
# execute query, parse result, put search rsp on q
#
async def browser_loop(browser_action_rq_q: multiprocessing.Queue, browser_action_rsp_q: multiprocessing.Queue):

    async with async_playwright() as p:
        browser: Browser = await p.chromium.launch(headless=False)
        browser_context: BrowserContext = await browser.new_context(color_scheme="dark")
        page: Page = await browser_context.new_page()

        await page.route("**/*", intercept_and_abort_image_requests)
        await page.route("**/*.svg", lambda svg_route: svg_route.abort())

        while True:
            try:
                browser_action_rq: BrowserActionRequest = browser_action_rq_q.get_nowait()
            except queue.Empty:
                await asyncio.sleep(0.1)
                continue

            if browser_action_rq.action == BrowserAction.TERMINATE:
                break

            browser_action_rsp_q.put(await handle_browser_action_request(page, browser_action_rq))

        await browser.close()


def browser_task(query_rq_q: multiprocessing.Queue, query_rsp_q: multiprocessing.Queue):
    asyncio.run(browser_loop(query_rq_q, query_rsp_q))
