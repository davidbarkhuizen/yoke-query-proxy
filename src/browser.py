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

# how long a page may take to close, after which the response goes out anyway.
# together with the time for a request, it is less than the server waits
CLOSE_TIMEOUT_S: float = 5


# the page is busy until the whole answer is there. the label above the answer
# does not help, as it becomes a summary such as "Identified the number as 56"
#
async def wait_for_answer(page: Page) -> None:

    answers = page.locator(".ask-center-content .llm-output")
    busy = page.locator("[aria-busy=true]")
    # only there once the page is done
    label = page.locator(".reasoning-label")

    while True:
        await asyncio.sleep(0.25)
        try:
            if await busy.count() > 0:
                continue
            done: bool = await label.count() > 0
            if await answers.count() > 0:
                return
            if done:
                raise RuntimeError("brave.ai could not answer: something went wrong there")
        except PlaywrightError:
            # the page changes its address after the question
            if page.is_closed():
                raise


async def query_external_llm(page: Page, query: str) -> str:

    await page.goto(ROOT_URL)

    query_textarea_id: str = "tap-input-field"
    query_textarea = page.locator("#" + f"{query_textarea_id}")
    await query_textarea.fill(query)

    button = page.locator("." + "tap-input-primary-button")
    await button.click()

    print("asking...")

    start_time = time.time()
    await wait_for_answer(page)
    print(f"answered in {time.time() - start_time} seconds")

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


async def close_page(page: Page) -> None:
    try:
        async with asyncio.timeout(CLOSE_TIMEOUT_S):
            await page.close()
    except Exception:
        # the answer matters more
        traceback.print_exc()


# always gives a response, as the server waits for one
#
# each request has a page of its own, which is closed whatever happens. the page
# of brave.ai goes on working after an answer, and takes more and more memory
#
async def handle_browser_action_request(context: BrowserContext, rq: BrowserActionRequest) -> BrowserActionResponse:

    page: Page | None = None
    try:
        async with asyncio.timeout(BROWSER_ACTION_TIMEOUT_S):
            page = await context.new_page()
            return BrowserActionResponse(uuid=rq.uuid, response=await execute_browser_action(page, rq))
    except TimeoutError:
        error = f"no answer within {BROWSER_ACTION_TIMEOUT_S} seconds"
    except Exception as e:
        # what it says can have the question in it, which does not belong into a log
        print(f"{type(e).__name__} in the browser")
        traceback.print_tb(e.__traceback__)
        error = str(e) or type(e).__name__
    finally:
        if page is not None:
            await close_page(page)

    return BrowserActionResponse(uuid=rq.uuid, error=error)


# launch browser
# loop, wait for search query on query q
# execute query, parse result, put search rsp on q
#
async def browser_loop(browser_action_rq_q: multiprocessing.Queue, browser_action_rsp_q: multiprocessing.Queue):

    async with async_playwright() as p:
        browser: Browser = await p.chromium.launch(headless=False)
        browser_context: BrowserContext = await browser.new_context(color_scheme="dark")

        await browser_context.route("**/*", intercept_and_abort_image_requests)
        await browser_context.route("**/*.svg", lambda svg_route: svg_route.abort())

        while True:
            try:
                browser_action_rq: BrowserActionRequest = browser_action_rq_q.get_nowait()
            except queue.Empty:
                await asyncio.sleep(0.1)
                continue

            if browser_action_rq.action == BrowserAction.TERMINATE:
                break

            browser_action_rsp_q.put(await handle_browser_action_request(browser_context, browser_action_rq))

        await browser.close()


def browser_task(query_rq_q: multiprocessing.Queue, query_rsp_q: multiprocessing.Queue):
    asyncio.run(browser_loop(query_rq_q, query_rsp_q))
