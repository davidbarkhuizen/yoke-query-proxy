from enum import Enum
from typing import Annotated

from pydantic import BaseModel, StringConstraints

VERSION = "0.0.1"

# how long the browser may take for one request
BROWSER_ACTION_TIMEOUT_S: float = 120


class QueryExternalLLMRequest(BaseModel):
    uuid: str
    # the page does not send an empty question
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class QueryExternalLLMResponse(BaseModel):
    uuid: str
    answer: str


class SearchInternetRequest(BaseModel):
    uuid: str
    search_expression: str


class SearchInternetResponse(BaseModel):
    uuid: str
    urls: list[str]


class BrowserAction(Enum):
    SEARCH_INTERNET = "SEARCH_INTERNET"
    QUERY_EXTERNAL_LLM = "QUERY_EXTERNAL_LLM"
    TERMINATE = "TERMINATE"


class BrowserActionRequest(BaseModel):
    uuid: str
    action: BrowserAction
    request: BaseModel | None


class BrowserActionResponse(BaseModel):
    uuid: str
    response: SearchInternetResponse | QueryExternalLLMResponse | None = None
    # why there is no response
    error: str | None = None
