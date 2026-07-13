import multiprocessing
import queue
from datetime import datetime
from time import sleep

import uvicorn
from fastapi import FastAPI

from config import QueryProxyConfig
from model import VERSION, QueryRequest, QueryResponse


def register_routes(app, query_rq_q: multiprocessing.Queue, query_rsp_q: multiprocessing.Queue):

    @app.get("/")
    async def get_root():
        now: datetime = datetime.now()
        FORMAT_STRING: str = "%Y-%m-%d %H:%M:%S"
        timestamp: str = now.strftime(FORMAT_STRING)
        return {"message": f"query-proxy {VERSION} {timestamp}"}

    @app.post("/")
    async def post_query(rq: QueryRequest):
        query_rq_q.put(rq.model_dump_json())

        query_rsp: QueryResponse | None = None
        while True:
            try:
                query_rsp = query_rsp_q.get_nowait()
                break
            except queue.Empty:
                sleep(0.1)
                continue

        return query_rsp


def server_task(config: QueryProxyConfig, query_rq_q: multiprocessing.Queue, query_rsp_q: multiprocessing.Queue):

    app = FastAPI()
    register_routes(app, query_rq_q, query_rsp_q)
    uvicorn.run(app, host=config.server.host, port=config.server.port)
