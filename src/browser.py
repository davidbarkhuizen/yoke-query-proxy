import asyncio
import multiprocessing
import queue
import time
import traceback
from typing import cast

from playwright.async_api import Browser, BrowserContext, Page, async_playwright

from brave.parse import extract_brave_ai_response_from_html
from model import (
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

    try:
        await page.goto(ROOT_URL)

        query_textarea_id: str = "tap-input-field"
        query_textarea = page.locator("#" + f"{query_textarea_id}")
        await query_textarea.fill(query)

        button = query_textarea = page.locator("." + "tap-input-primary-button")
        await button.click()

        print("asking...")

        answered: bool = False
        start_time = time.time()
        while not answered:
            time.sleep(1)

            reasoning_label = page.locator("." + "reasoning-label")
            try:
                _ = await reasoning_label.is_visible(timeout=1000)
            except:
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

        # with open("rsp.html", "tw") as markdown_file:
        #     markdown_file.write(html_str)

        markdown_str: str = await extract_brave_ai_response_from_html(html_str)

        # with open("rsp.md", "tw") as markdown_file:
        #     markdown_file.write(markdown_str)

        return markdown_str

    except Exception as e:
        return "\n".join([str(e), traceback.format_exc()])


async def search_internet(page: Page, search_expression: str) -> list[str]:
    return list()


async def intercept_and_abort_image_requests(route):
    if route.request.resource_type == "image":
        await route.abort()
    else:
        await route.continue_()


async def qyery_external_llm(page: Page, rq: QueryExternalLLMRequest) -> QueryExternalLLMResponse:
    answer_text: str = await query_external_llm(page, rq.query)
    return QueryExternalLLMResponse(uuid=rq.uuid, answer=answer_text)

    return BrowserActionResponse(uuid=rq.uuid, response=QueryExternalLLMResponse(uuid=rq.uuid, answer=answer_text))


async def handle_browser_action_request(page: Page, rq: BrowserActionRequest) -> BrowserActionResponse:

    match rq.action:
        case BrowserAction.QUERY_EXTERNAL_LLM:
            if not isinstance(rq.request, QueryExternalLLMRequest):
                raise TypeError()
            return query_external_llm(rq.request)
        case BrowserAction.SEARCH_INTERNET:
            if not isinstance(rq.request, SearchInternetRequest):
                raise TypeError()
            search_internet_rq: SearchInternetRequest = rq.request

            urls: list[str] = await search_internet(page, search_internet_rq.search_terms)
            return BrowserActionResponse(uuid=rq.uuid, response=SearchInternetResponse(uuid=rq.uuid, urls=urls))
        case BrowserAction.TERMINATE:
            raise ValueError()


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
            browser_action_rq: BrowserActionRequest | None = None
            try:
                browser_action_rq = browser_action_rq_q.get_nowait()
                if browser_action_rq is None:
                    break
                if browser_action_rq.request is None:
                    break

                query_rq: QueryExternalLLMRequest = cast(QueryExternalLLMRequest, browser_action_rq.request)
                answer: str = await query_external_llm(page, query_rq.query)

                browser_action_rsp_q.put(
                    BrowserActionResponse(
                        uuid=browser_action_rq.uuid,
                        response=QueryExternalLLMResponse(uuid=query_rq.uuid, answer=answer),
                    )
                )
            except queue.Empty:
                time.sleep(0.1)
                continue

        await browser.close()


def browser_task(query_rq_q: multiprocessing.Queue, query_rsp_q: multiprocessing.Queue):
    asyncio.run(browser_loop(query_rq_q, query_rsp_q))
