import multiprocessing
import queue
from multiprocessing import Queue
from time import sleep

from rich.console import Console
from rich.markdown import Markdown

from browser import browser_task
from common.id import new_uuid
from config import QueryProxyConfig, configure_from_json_file
from model import (
    BrowserAction,
    BrowserActionRequest,
    BrowserActionResponse,
    QueryExternalLLMRequest,
    QueryExternalLLMResponse,
)
from server import server_task

SERVER_END_TIMEOUT_S: float = 5


def run_loop(config: QueryProxyConfig):

    console = Console()

    def display_text_as_markdown(text: str):
        console.print(Markdown(text))

    browser_action_rq_q = Queue()
    browser_action_rsp_q = Queue()

    browser_process = multiprocessing.Process(
        target=browser_task,
        args=(
            browser_action_rq_q,
            browser_action_rsp_q,
        ),
    )
    browser_process.start()

    server_process = multiprocessing.Process(
        target=server_task,
        args=(
            config,
            browser_action_rq_q,
            browser_action_rsp_q,
        ),
    )
    server_process.start()

    while input("enter exit to terminate").lower().strip() != "exit":
        continue

    browser_action_rq_q.put(BrowserActionRequest(uuid=new_uuid(), action=BrowserAction.TERMINATE, request=None))
    browser_process.join()
    # not by force at once, as it deletes the file that yoke finds it by
    server_process.terminate()
    server_process.join(SERVER_END_TIMEOUT_S)
    server_process.kill()


if __name__ == "__main__":
    config: QueryProxyConfig = configure_from_json_file()
    run_loop(config)
