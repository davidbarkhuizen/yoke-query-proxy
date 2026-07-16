from enum import Enum

from pydantic import BaseModel

VERSION = "0.0.1"


class QueryExternalLLMRequest(BaseModel):
    uuid: str
    query: str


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
    response: SearchInternetResponse | QueryExternalLLMResponse
