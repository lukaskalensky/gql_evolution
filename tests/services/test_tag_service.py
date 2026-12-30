import dataclasses
import datetime
import types
import uuid

import pytest

from src.DBDefinitions import TagEntityModel, TagModel, TagTypeModel
from src.ServiceDefinitions.BaseService import ServiceExceptionWithCode
from src.ServiceDefinitions.Domain_Tags import ErrorCodes
from src.ServiceDefinitions.Domain_Tags.TagAccess import TAG_RBACOBJECT_ID
from tests.services.conftest import TAG_TEST_USER_ID


def service(ctx):
    return ctx.Services.TagService


async def create_tag(ctx, **attributes):
    return await service(ctx).Create(ctx=ctx, entity=TagModel(name='important', label='Důležité', **attributes))


async def assert_fails(code, coroutine):
    with pytest.raises(ServiceExceptionWithCode) as exc_info:
        await coroutine
    assert exc_info.value.code == code


@pytest.mark.asyncio
async def test_tag_crud_with_existing_type(tag_ctx):
    tag_type = await tag_ctx.Services.TagTypeService.Create(ctx=tag_ctx, entity=TagTypeModel(name='Priorita'))
    tag = await create_tag(tag_ctx, color='#ff0000', type_id=tag_type.id)

    assert (await service(tag_ctx).ReadById(ctx=tag_ctx, id=tag.id)).type_id == tag_type.id
    assert [row.id for row in await service(tag_ctx).ReadPage(ctx=tag_ctx, where={'name': {'_eq': 'important'}})] == [tag.id]

    updated = await service(tag_ctx).Update(
        ctx=tag_ctx,
        entity=TagModel(id=tag.id, lastchange=tag.lastchange, label='Velmi důležité', type_id=tag_type.id),
    )
    assert updated.label == 'Velmi důležité'

    await service(tag_ctx).Delete(ctx=tag_ctx, entity=TagModel(id=tag.id, lastchange=updated.lastchange))
    assert await service(tag_ctx).ReadById(ctx=tag_ctx, id=tag.id) is None


@pytest.mark.asyncio
async def test_tag_without_type_is_allowed(tag_ctx):
    tag = await create_tag(tag_ctx)
    assert tag.type_id is None


@pytest.mark.asyncio
async def test_tag_create_and_update_reject_missing_type(tag_ctx):
    await assert_fails(ErrorCodes.TAG_TYPE_REFERENCE_NOT_FOUND, create_tag(tag_ctx, type_id=uuid.uuid4()))

    tag = await create_tag(tag_ctx)
    await assert_fails(
        ErrorCodes.TAG_TYPE_REFERENCE_NOT_FOUND,
        service(tag_ctx).Update(ctx=tag_ctx, entity=TagModel(id=tag.id, lastchange=tag.lastchange, type_id=uuid.uuid4())),
    )


@pytest.mark.asyncio
async def test_tag_update_and_delete_reject_stale_lastchange(tag_ctx):
    tag = await create_tag(tag_ctx)
    stale = tag.lastchange - datetime.timedelta(days=1)

    await assert_fails(ErrorCodes.TAG_CONFLICT, service(tag_ctx).Update(ctx=tag_ctx, entity=TagModel(id=tag.id, lastchange=stale, label='x')))
    await assert_fails(ErrorCodes.TAG_CONFLICT, service(tag_ctx).Delete(ctx=tag_ctx, entity=TagModel(id=tag.id, lastchange=stale)))


@pytest.mark.asyncio
async def test_tag_update_and_delete_reject_unknown_id(tag_ctx):
    unknown = TagModel(id=uuid.uuid4(), lastchange=datetime.datetime.now())

    await assert_fails(ErrorCodes.TAG_NOT_FOUND, service(tag_ctx).Update(ctx=tag_ctx, entity=unknown))
    await assert_fails(ErrorCodes.TAG_NOT_FOUND, service(tag_ctx).Delete(ctx=tag_ctx, entity=unknown))


@pytest.mark.asyncio
async def test_tag_delete_rejects_assigned_tag(tag_ctx):
    tag = await create_tag(tag_ctx)
    await tag_ctx.loaders.TagEntityModel.insert(TagEntityModel(entity_id=uuid.uuid4(), entity_type_id=uuid.uuid4(), tag_id=tag.id))

    await assert_fails(ErrorCodes.TAG_HAS_ASSIGNMENTS, service(tag_ctx).Delete(ctx=tag_ctx, entity=TagModel(id=tag.id)))
    assert await service(tag_ctx).ReadById(ctx=tag_ctx, id=tag.id) is not None


@pytest.mark.asyncio
async def test_update_by_owner_is_only_for_own_personal_tag(tag_ctx):
    personal = await create_tag(tag_ctx, color='#ff0000', rbacobject_id=TAG_TEST_USER_ID)
    group_tag = await create_tag(tag_ctx, rbacobject_id=uuid.uuid4())
    other = dataclasses.replace(tag_ctx, user={'id': str(uuid.uuid4())})
    anonymous = dataclasses.replace(tag_ctx, user=None)

    def change(tag):
        return types.SimpleNamespace(id=tag.id, lastchange=tag.lastchange, label='Nový popisek', changedby_id=None)

    await assert_fails(ErrorCodes.TAG_NOT_OWNER, service(tag_ctx).UpdateByOwner(ctx=other, entity=change(personal)))
    await assert_fails(ErrorCodes.TAG_USER_REQUIRED, service(tag_ctx).UpdateByOwner(ctx=anonymous, entity=change(personal)))
    # Založit tag skupiny nestačí, patří skupině.
    await assert_fails(ErrorCodes.TAG_NOT_OWNER, service(tag_ctx).UpdateByOwner(ctx=tag_ctx, entity=change(group_tag)))

    updated = await service(tag_ctx).UpdateByOwner(ctx=tag_ctx, entity=change(personal))
    assert (updated.label, updated.color) == ('Nový popisek', '#ff0000')


@pytest.mark.asyncio
async def test_delete_with_assignments(tag_ctx):
    tag, kept = await create_tag(tag_ctx), await create_tag(tag_ctx)
    assignments = tag_ctx.Services.TagEntityService
    for tag_id in (tag.id, tag.id, kept.id):
        await assignments.AssignTag(ctx=tag_ctx, entity=TagEntityModel(entity_id=uuid.uuid4(), entity_type_id=uuid.uuid4(), tag_id=tag_id))
    stale = TagModel(id=tag.id, lastchange=tag.lastchange - datetime.timedelta(days=1))
    entity = TagModel(id=tag.id, lastchange=tag.lastchange)

    await assert_fails(ErrorCodes.TAG_HAS_ASSIGNMENTS, service(tag_ctx).Delete(ctx=tag_ctx, entity=entity))
    await assert_fails(ErrorCodes.TAG_CONFLICT, service(tag_ctx).DeleteWithAssignments(ctx=tag_ctx, entity=stale))
    assert len(await assignments.ReadByTag(ctx=tag_ctx, tag_id=tag.id)) == 2

    await service(tag_ctx).DeleteWithAssignments(ctx=tag_ctx, entity=entity)
    assert await service(tag_ctx).ReadById(ctx=tag_ctx, id=tag.id) is None
    assert await assignments.ReadByTag(ctx=tag_ctx, tag_id=tag.id) == []
    assert len(await assignments.ReadByTag(ctx=tag_ctx, tag_id=kept.id)) == 1


UNIVERSITY, GROUP, LEAVER, COLLEAGUE = TAG_RBACOBJECT_ID, *(uuid.uuid4() for _ in range(3))


def group_answer(ctx, answer):
    """Odpověď UG na dotaz, jestli id patří skupině."""

    async def ug_client(query, variables):
        assert 'groupById' in query
        if isinstance(answer, Exception):
            raise answer
        return answer

    ctx.ug_client = ug_client


def not_group(id):
    return {'data': {'groupById': {'id': str(id), 'created': None, 'lastchange': None}}}


async def assignments_after_cleanup(ctx, answer, user_id=LEAVER):
    """Založí tagy všech druhů, každý přiřadí odcházející i kolega, a spustí úklid."""
    scopes = {'none': None, 'university': UNIVERSITY, 'group': GROUP, 'leaver': LEAVER, 'colleague': COLLEAGUE}
    names = {}
    for name, scope in scopes.items():
        tag = await create_tag(ctx, rbacobject_id=scope)
        names[tag.id] = name
        for owner in (LEAVER, COLLEAGUE):
            await ctx.loaders.TagEntityModel.insert(TagEntityModel(entity_id=uuid.uuid4(), tag_id=tag.id, owner_id=owner))
    group_answer(ctx, answer)
    error = None
    try:
        result = await service(ctx).CleanupUser(ctx, user_id)
    except ServiceExceptionWithCode as e:
        result, error = None, e.code
    tags = {names[row.id] for row in await service(ctx).SelectBy(ctx.loaders.TagModel)}
    rows = await service(ctx).SelectBy(ctx.loaders.TagEntityModel)
    return result, error, tags, {(names[row.tag_id], row.owner_id) for row in rows}


@pytest.mark.asyncio
async def test_cleanup_user_deletes_personal_tags_and_university_assignments(tag_ctx):
    result, error, tags, rows = await assignments_after_cleanup(tag_ctx, not_group(LEAVER))
    assert error is None
    # Osobní tag má dvě přiřazení (i cizí), k tomu dvě přiřazení odcházejícího s univerzitními tagy.
    assert (result.user_id, result.deleted_tags, result.deleted_assignments) == (LEAVER, 1, 4)
    assert tags == {'none', 'university', 'group', 'colleague'}
    assert rows == {(name, COLLEAGUE) for name in tags} | {('group', LEAVER), ('colleague', LEAVER)}

    again = await service(tag_ctx).CleanupUser(tag_ctx, LEAVER)
    assert (again.deleted_tags, again.deleted_assignments) == (0, 0)


GROUP_ROW = {'id': str(GROUP), 'created': '2026-01-01T00:00:00', 'lastchange': None}


@pytest.mark.asyncio
@pytest.mark.parametrize('user_id, answer, code', [
    (UNIVERSITY, not_group(UNIVERSITY), ErrorCodes.TAG_CLEANUP_NOT_USER),
    (GROUP, {'data': {'groupById': GROUP_ROW}}, ErrorCodes.TAG_CLEANUP_NOT_USER),
    (GROUP, ConnectionError('ug down'), ErrorCodes.TAG_CLEANUP_UNVERIFIED),
    (GROUP, {'data': None}, ErrorCodes.TAG_CLEANUP_UNVERIFIED),
    (GROUP, {'data': {'groupById': None}, 'errors': [{'message': 'Unauthenticated'}]}, ErrorCodes.TAG_CLEANUP_UNVERIFIED),
])
async def test_cleanup_user_never_deletes_group_tags(tag_ctx, user_id, answer, code):
    _, error, tags, rows = await assignments_after_cleanup(tag_ctx, answer, user_id)
    assert error == code
    assert (len(tags), len(rows)) == (5, 10)
