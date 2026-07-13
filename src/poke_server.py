import uuid

import requests

from config import QueryProxyConfig, configure_from_json_file
from model import QueryRequest, QueryResponse

if __name__ == "__main__":
    config: QueryProxyConfig = configure_from_json_file()
    query: str = "what is the colour purple ?"

    rq: QueryRequest = QueryRequest(uuid=str(uuid.uuid4()), query=query)

    response = requests.post(f"http://localhost:{config.server.port}", json=rq.model_dump(), timeout=(1, 60))

    response.raise_for_status()

    query_rsp: QueryResponse = QueryResponse.model_validate(response.json())
    print(query_rsp)
