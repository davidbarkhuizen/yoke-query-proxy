import uuid

from pydantic import BaseModel


class QueryRequest(BaseModel):
    text: str
    uuid: str = str(uuid.uuid4())


class QueryResponse(BaseModel):
    uuid: str
    markdown_text: str
