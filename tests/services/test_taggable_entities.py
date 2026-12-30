"""Ověření označované entity proti skutečnému HTTP serveru, který napodobuje cizí subgraf."""

import types
import uuid

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestServer

from src.DBDefinitions import TagEntityModel, TagModel
from src.ServiceDefinitions.BaseService import ServiceExceptionWithCode
from src.ServiceDefinitions.Domain_Tags import ErrorCodes, TaggableEntities
from src.ServiceDefinitions.Domain_Tags.TaggableEntities import TAGGABLE_ENTITIES, ensure_taggable
from src.ServiceDefinitions.ServiceContext import ServiceContext

ENTITIES = list(TAGGABLE_ENTITIES.values())
ROW = {'id': 'x', 'created': '2026-01-01T00:00:00', 'lastchange': None}


@pytest_asyncio.fixture
async def subgraph(monkeypatch):
    """Falešný subgraf: test mu nastaví odpověď a přečte si, co dostal."""
    state = types.SimpleNamespace(reply={'data': {'entity': ROW}}, status=200, requests=[])

    async def handle(request):
        state.requests.append((dict(request.cookies), await request.json()))
        return web.json_response(state.reply, status=state.status)

    app = web.Application()
    app.router.add_post('/gql', handle)
    server = TestServer(app)
    await server.start_server()
    for entity in ENTITIES:
        monkeypatch.setenv(entity.url_variable, str(server.make_url('/gql')))
    yield state
    await server.close()


def ctx_with(cookies=None, headers=None):
    return ServiceContext(loaders=None, request=types.SimpleNamespace(cookies=cookies or {}, headers=headers or {}))


async def assert_fails(code, coroutine):
    with pytest.raises(ServiceExceptionWithCode) as exc_info:
        await coroutine
    assert exc_info.value.code == code


def test_registry():
    assert {entity.query_field for entity in ENTITIES} == {'projectById', 'eventById', 'subjectById', 'studyPlanById'}
    assert len(TAGGABLE_ENTITIES) == len(ENTITIES) == 4


@pytest.mark.asyncio
@pytest.mark.parametrize('entity', ENTITIES, ids=lambda entity: entity.query_field)
async def test_visible_entity_is_accepted(subgraph, entity):
    entity_id = uuid.uuid4()
    await ensure_taggable(ctx_with(), entity.type_id, entity_id)

    [(_, body)] = subgraph.requests
    assert f'{entity.query_field}(id: $id)' in body['query']
    assert body['variables'] == {'id': str(entity_id)}


@pytest.mark.asyncio
@pytest.mark.parametrize('request_data, cookies', [
    ({'cookies': {'authorization': 'jwt'}}, {'authorization': 'jwt'}),
    ({'headers': {'Authorization': 'Bearer jwt'}}, {'authorization': 'jwt'}),
    ({'headers': {'Authorization': 'Basic jwt'}}, {}),
    ({}, {}),
])
async def test_service_is_asked_on_behalf_of_the_user(subgraph, request_data, cookies):
    await ensure_taggable(ctx_with(**request_data), ENTITIES[0].type_id, uuid.uuid4())
    assert subgraph.requests[0][0] == cookies


@pytest.mark.asyncio
@pytest.mark.parametrize('reply, status, code', [
    ({'data': {'entity': None}}, 200, ErrorCodes.TAG_ENTITY_TARGET_NOT_FOUND),
    ({'data': {'entity': {'id': 'x', 'created': None, 'lastchange': None}}}, 200, ErrorCodes.TAG_ENTITY_TARGET_NOT_FOUND),
    ({'data': None, 'errors': [{'message': 'denied'}]}, 200, ErrorCodes.TAG_ENTITY_TARGET_NOT_FOUND),
    ({}, 500, ErrorCodes.TAG_ENTITY_TARGET_UNVERIFIED),
    ({'unexpected': 1}, 200, ErrorCodes.TAG_ENTITY_TARGET_UNVERIFIED),
])
async def test_entity_is_rejected(subgraph, reply, status, code):
    subgraph.reply, subgraph.status = reply, status
    await assert_fails(code, ensure_taggable(ctx_with(), ENTITIES[0].type_id, uuid.uuid4()))


@pytest.mark.asyncio
async def test_unknown_type_is_rejected_without_asking(subgraph):
    await assert_fails(ErrorCodes.TAG_ENTITY_TYPE_NOT_SUPPORTED, ensure_taggable(ctx_with(), uuid.uuid4(), uuid.uuid4()))
    assert subgraph.requests == []


@pytest.mark.asyncio
async def test_unreachable_service_is_rejected(monkeypatch):
    monkeypatch.setenv(ENTITIES[0].url_variable, 'http://127.0.0.1:9/gql')
    await assert_fails(ErrorCodes.TAG_ENTITY_TARGET_UNVERIFIED, ensure_taggable(ctx_with(), ENTITIES[0].type_id, uuid.uuid4()))


@pytest.mark.asyncio
async def test_assign_tag_verifies_the_entity(tag_ctx, subgraph, monkeypatch):
    monkeypatch.setattr(TaggableEntities, 'ensure_taggable', ensure_taggable)
    service = tag_ctx.Services.TagEntityService
    tag = await tag_ctx.Services.TagService.Create(ctx=tag_ctx, entity=TagModel(name='t'))

    def assignment():
        return TagEntityModel(entity_id=uuid.uuid4(), entity_type_id=ENTITIES[0].type_id, tag_id=tag.id)

    assert (await service.AssignTag(ctx=tag_ctx, entity=assignment())).tag_id == tag.id
    subgraph.reply = {'data': {'entity': None}}
    await assert_fails(ErrorCodes.TAG_ENTITY_TARGET_NOT_FOUND, service.AssignTag(ctx=tag_ctx, entity=assignment()))
    assert len(await service.ReadByTag(ctx=tag_ctx, tag_id=tag.id)) == 1
