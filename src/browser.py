import asyncio
import multiprocessing
import queue
from time import sleep

from playwright.async_api import Browser, BrowserContext, Page, async_playwright

from brave.parse import extract_brave_ai_response_from_html
from model import QueryRequest, QueryResponse

ROOT_URL: str = "https://brave.ai"


async def query(page: Page, query: str) -> str:

    await page.goto(ROOT_URL)

    query_textarea_id: str = "tap-input-field"
    query_textarea = page.locator("#" + f"{query_textarea_id}")
    await query_textarea.fill(query)

    button = query_textarea = page.locator("." + "tap-input-primary-button")
    await button.click()

    # <div class="answering-label desktop-default-regular t-tertiary line-clamp-1 svelte-dayxn">Finished</div>
    answered: bool = False
    while not answered:
        sleep(1)
        answering_label = page.locator("." + "answering-label")
        answering_label_count: int = await answering_label.count()
        if answering_label_count > 1:  # searching & answering
            continue
        inner_text = await answering_label.inner_text()
        if inner_text.strip().lower() == "finished":
            answered = True
        else:
            print("answer not yet complete...")
    print("answered")

    answered_content = page.locator("." + "ask-center-content")

    html_str: str = await answered_content.inner_html()

    with open("rsp.html", "tw") as markdown_file:
        markdown_file.write(html_str)

    markdown_str: str = await extract_brave_ai_response_from_html(html_str)

    with open("rsp.md", "tw") as markdown_file:
        markdown_file.write(markdown_str)

    return markdown_str


async def intercept_and_abort_image_requests(route):
    if route.request.resource_type == "image":
        await route.abort()
    else:
        await route.continue_()


# launch browser
# loop, wait for search query on query q
# execute query, parse result, put search rsp on q
#
async def browser_loop(query_rq_q: multiprocessing.Queue, query_rsp_q: multiprocessing.Queue):

    async with async_playwright() as p:
        browser: Browser = await p.chromium.launch(headless=False)
        browser_context: BrowserContext = await browser.new_context(color_scheme="dark")
        page: Page = await browser_context.new_page()

        await page.route("**/*", intercept_and_abort_image_requests)
        await page.route("**/*.svg", lambda svg_route: svg_route.abort())

        while True:
            query_rq: QueryRequest | None = None
            try:
                query_rq_str: str = query_rq_q.get_nowait()
                if query_rq_str is None:
                    break
                query_rq = QueryRequest.model_validate_json(query_rq_str)
                rsp_text: str = await query(page, query_rq.text)
                query_rsp_q.put(QueryResponse(uuid=query_rq.uuid, markdown_text=rsp_text))
            except queue.Empty:
                sleep(0.1)
                continue

        await browser.close()


def browser_task(command_q: multiprocessing.Queue, response_q: multiprocessing.Queue):
    asyncio.run(browser_loop(command_q, response_q))
