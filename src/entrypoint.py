import multiprocessing
import queue
import uuid
from multiprocessing import Queue
from time import sleep

from rich.console import Console
from rich.markdown import Markdown

from browser import browser_task
from config import QueryProxyConfig, configure_from_json_file
from model import QueryRequest, QueryResponse
from server import server_task


def run_loop(config: QueryProxyConfig):

    console = Console()

    def display_text_as_markdown(text: str):
        console.print(Markdown(text))

    query_rq_q = Queue()
    query_rsp_q = Queue()

    browser_process = multiprocessing.Process(
        target=browser_task,
        args=(
            query_rq_q,
            query_rsp_q,
        ),
    )
    browser_process.start()

    server_process = multiprocessing.Process(
        target=server_task,
        args=(
            config,
            query_rq_q,
            query_rsp_q,
        ),
    )
    server_process.start()

    query: str = ""
    while (query := input("query external LLM > ")) != "exit":
        query_rq_q.put(QueryRequest(query=query, uuid=str(uuid.uuid4())).model_dump_json())

        while True:
            try:
                query_rsp: QueryResponse = query_rsp_q.get_nowait()
                print()
                display_text_as_markdown(query_rsp.markdown)
                print()
                break
            except queue.Empty:
                sleep(0.1)
                continue

    query_rq_q.put(None)
    browser_process.join()
    server_process.kill()


if __name__ == "__main__":
    config: QueryProxyConfig = configure_from_json_file()
    run_loop(config)
