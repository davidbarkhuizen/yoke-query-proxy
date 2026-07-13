import uuid

import requests
from rich.console import Console
from rich.markdown import Markdown

from config import QueryProxyConfig, configure_from_json_file
from model import QueryRequest, QueryResponse

if __name__ == "__main__":
    config: QueryProxyConfig = configure_from_json_file()
    query: str = input("query external LLM > ")

    rq: QueryRequest = QueryRequest(uuid=str(uuid.uuid4()), query=query)

    response = requests.post(f"http://localhost:{config.server.port}", json=rq.model_dump(), timeout=(1, 60))

    response.raise_for_status()

    query_rsp: QueryResponse = QueryResponse.model_validate(response.json())

    console = Console()

    def display_text_as_markdown(text: str):
        console.print(Markdown(text))

    display_text_as_markdown(query_rsp.markdown)
