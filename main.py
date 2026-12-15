from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from strawberry.fastapi import GraphQLRouter
import os
from src.DBDefinitions.runtime import Database, DatabaseSettings
from src.GraphTypeDefinitions.GraphQLContext import GraphQLContext
from src.GraphTypeDefinitions.schema import schema


@asynccontextmanager
async def lifespan(app: FastAPI):
    await Database().start(DatabaseSettings())
    try:
        yield
    finally:
        await Database().stop()


async def get_gql_context(request: Request):
    return GraphQLContext(
        request=request,
        session_maker_factory=lambda: Database().session_maker,
    )


app = FastAPI(
    title='Event demo federated GraphQL endpoint',
    lifespan=lifespan,
)
app.include_router(GraphQLRouter(schema, context_getter=get_gql_context), prefix='/gql')


from prometheus_fastapi_instrumentator import Instrumentator
Instrumentator().instrument(app, metric_namespace="gql_evolution").expose(app, endpoint="/metrics")



@app.get("/voyager", response_class=FileResponse)
async def voyager():
    return os.path.realpath("./src/Htmls/voyager.html")


@app.get("/doc", response_class=FileResponse)
async def doc():
    return os.path.realpath("./src/Htmls/liveschema.html")


@app.get("/ui", response_class=FileResponse)
async def ui():
    return os.path.realpath("./src/Htmls/livedata.html")


@app.get("/test", response_class=FileResponse)
async def test():
    return os.path.realpath("./src/Htmls/tests.html")
