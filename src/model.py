from pydantic import BaseModel

VERSION = "0.0.1"


class QueryRequest(BaseModel):
    uuid: str
    query: str


class QueryResponse(BaseModel):
    uuid: str
    markdown: str
