import dataclasses
import datetime
import types
import uuid

import pytest
import pytest_asyncio
from sqlalchemy.exc import IntegrityError

from src.DBDefinitions import TagEntityModel, TagModel
from src.ServiceDefinitions.BaseService import ServiceExceptionWithCode
from src.ServiceDefinitions.Domain_Tags import ErrorCodes
from src.ServiceDefinitions.Domain_Tags.TagAccess import TAG_RBACOBJECT_ID
from src.ServiceDefinitions.Domain_Tags.TagEntityService import TagEntityService
from tests.services.conftest import TAG_TEST_USER_ID


def service(ctx):
    return ctx.Services.TagEntityService


def assignment(tag_id, entity_id=None, entity_type_id=None):
    return TagEntityModel(entity_id=entity_id or uuid.uuid4(), entity_type_id=entity_type_id or uuid.uuid4(), tag_id=tag_id)


async def assert_fails(code, coroutine):
    with pytest.raises(ServiceExceptionWithCode) as exc_info:
        await coroutine
    assert exc_info.value.code == code


@pytest_asyncio.fixture
async def tag(tag_ctx):
    return await tag_ctx.Services.TagService.Create(ctx=tag_ctx, entity=TagModel(name='important', label='Důležité'))


@pytest.mark.asyncio
async def test_project_a_gets_two_tags(tag_ctx, tag):
    """Scénář ze zadání: Project A -> Důležité, K projednání."""
    review = await tag_ctx.Services.TagService.Create(ctx=tag_ctx, entity=TagModel(name='review', label='K projednání'))
    project_a, project_type = uuid.uuid4(), uuid.uuid4()

    await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id, project_a, project_type))
    await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(review.id, project_a, project_type))

    rows = await service(tag_ctx).ReadByEntity(ctx=tag_ctx, entity_id=project_a)
    assert {row.tag_id for row in rows} == {tag.id, review.id}
    assert {row.owner_id for row in rows} == {TAG_TEST_USER_ID}


@pytest.mark.asyncio
async def test_assign_is_idempotent_for_the_same_owner(tag_ctx, tag):
    entity_id, entity_type_id = uuid.uuid4(), uuid.uuid4()

    first = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id, entity_id, entity_type_id))
    second = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id, entity_id, entity_type_id))

    assert first.id == second.id
    assert len(await service(tag_ctx).ReadByEntity(ctx=tag_ctx, entity_id=entity_id)) == 1


@pytest.mark.asyncio
async def test_two_users_can_assign_the_same_tag(tag_ctx, tag):
    entity_id, entity_type_id = uuid.uuid4(), uuid.uuid4()
    other_ctx = dataclasses.replace(tag_ctx, user=types.SimpleNamespace(id=uuid.uuid4()))

    await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id, entity_id, entity_type_id))
    await service(tag_ctx).AssignTag(ctx=other_ctx, entity=assignment(tag.id, entity_id, entity_type_id))

    assert len(await service(tag_ctx).ReadByEntity(ctx=tag_ctx, entity_id=entity_id)) == 2


@pytest.mark.asyncio
async def test_assign_overrides_owner_supplied_by_caller(tag_ctx, tag):
    entity = assignment(tag.id)
    entity.owner_id = uuid.uuid4()

    created = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=entity)

    assert created.owner_id == TAG_TEST_USER_ID


@pytest.mark.asyncio
async def test_assign_requires_user(tag_ctx, tag):
    anonymous = dataclasses.replace(tag_ctx, user=None)

    await assert_fails(ErrorCodes.TAG_ENTITY_USER_REQUIRED, service(tag_ctx).AssignTag(ctx=anonymous, entity=assignment(tag.id)))


@pytest.mark.asyncio
@pytest.mark.parametrize('missing', ['entity_id', 'entity_type_id', 'tag_id'])
async def test_assign_requires_all_identifiers(tag_ctx, tag, missing):
    entity = assignment(tag.id)
    setattr(entity, missing, None)

    await assert_fails(ErrorCodes.TAG_ENTITY_INVALID_INPUT, service(tag_ctx).AssignTag(ctx=tag_ctx, entity=entity))


@pytest.mark.asyncio
async def test_assign_rejects_missing_tag(tag_ctx):
    await assert_fails(ErrorCodes.TAG_ENTITY_TAG_NOT_FOUND, service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(uuid.uuid4())))


@pytest.mark.asyncio
async def test_unassign_by_owner(tag_ctx, tag):
    created = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id))

    await service(tag_ctx).UnassignTag(ctx=tag_ctx, entity=TagEntityModel(id=created.id, lastchange=created.lastchange))

    assert await service(tag_ctx).ReadById(ctx=tag_ctx, id=created.id) is None


@pytest.mark.asyncio
async def test_unassign_rejects_other_user(tag_ctx, tag):
    created = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id))
    other_ctx = dataclasses.replace(tag_ctx, user={'id': str(uuid.uuid4())})

    await assert_fails(ErrorCodes.TAG_ENTITY_NOT_OWNER, service(tag_ctx).UnassignTag(ctx=other_ctx, entity=TagEntityModel(id=created.id)))
    assert await service(tag_ctx).ReadById(ctx=tag_ctx, id=created.id) is not None


@pytest.mark.asyncio
async def test_unassign_rejects_stale_lastchange(tag_ctx, tag):
    created = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id))
    stale = created.lastchange - datetime.timedelta(days=1)

    await assert_fails(ErrorCodes.TAG_ENTITY_CONFLICT, service(tag_ctx).UnassignTag(ctx=tag_ctx, entity=TagEntityModel(id=created.id, lastchange=stale)))


@pytest.mark.asyncio
async def test_unassign_rejects_unknown_id(tag_ctx):
    await assert_fails(ErrorCodes.TAG_ENTITY_NOT_FOUND, service(tag_ctx).UnassignTag(ctx=tag_ctx, entity=TagEntityModel(id=uuid.uuid4())))


@pytest.mark.asyncio
async def test_read_by_entity_filters_by_entity_type(tag_ctx, tag):
    entity_id, wanted_type = uuid.uuid4(), uuid.uuid4()
    wanted = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id, entity_id, wanted_type))
    await service(tag_ctx).Create(ctx=tag_ctx, entity=assignment(tag.id, entity_id, uuid.uuid4()))

    rows = await service(tag_ctx).ReadByEntity(ctx=tag_ctx, entity_id=entity_id, entity_type_id=wanted_type)

    assert [row.id for row in rows] == [wanted.id]


@pytest.mark.asyncio
async def test_read_by_tag_sees_assignment_created_in_same_session(tag_ctx, tag):
    assert await service(tag_ctx).ReadByTag(ctx=tag_ctx, tag_id=tag.id) == []

    created = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id))

    assert [row.id for row in await service(tag_ctx).ReadByTag(ctx=tag_ctx, tag_id=tag.id)] == [created.id]


@pytest.mark.asyncio
async def test_update_moves_assignment_to_existing_tag_only(tag_ctx, tag):
    review = await tag_ctx.Services.TagService.Create(ctx=tag_ctx, entity=TagModel(name='review'))
    created = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id))

    class PatchInput:
        id = created.id
        lastchange = created.lastchange
        tag_id = uuid.uuid4()

    await assert_fails(ErrorCodes.TAG_ENTITY_TAG_NOT_FOUND, service(tag_ctx).Update(ctx=tag_ctx, entity=PatchInput()))

    PatchInput.tag_id = review.id
    updated = await service(tag_ctx).Update(ctx=tag_ctx, entity=PatchInput())
    assert updated.tag_id == review.id


def patch(row, tag_id, lastchange=None):
    return types.SimpleNamespace(id=row.id, lastchange=lastchange or row.lastchange, tag_id=tag_id, changedby_id=None)


def as_other_user(ctx):
    return dataclasses.replace(ctx, user={'id': str(uuid.uuid4())})


@pytest_asyncio.fixture
async def review(tag_ctx):
    return await tag_ctx.Services.TagService.Create(ctx=tag_ctx, entity=TagModel(name='review', label='K projednání'))


@pytest.fixture
def blind_first_select(monkeypatch):
    """První kontrola duplicit nic nenajde, jako když souběžný požadavek zapíše až po ní."""
    cls = TagEntityService
    original = cls.SelectBy
    calls = []

    async def select_by(loader, **filters):
        calls.append(filters)
        return [] if len(calls) == 1 else await original(loader, **filters)

    return lambda: monkeypatch.setattr(cls, 'SelectBy', select_by)


@pytest.mark.asyncio
async def test_owner_replaces_tag_and_nothing_else(tag_ctx, tag, review):
    created = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id))
    before = (created.entity_id, created.entity_type_id, created.owner_id)
    old_lastchange = created.lastchange

    updated = await service(tag_ctx).ReplaceTagByOwner(ctx=tag_ctx, entity=patch(created, review.id))

    assert updated.tag_id == review.id
    assert (updated.entity_id, updated.entity_type_id, updated.owner_id) == before
    assert updated.changedby_id == TAG_TEST_USER_ID
    assert updated.lastchange != old_lastchange


@pytest.mark.asyncio
async def test_replace_by_owner_rejects_other_and_anonymous_user(tag_ctx, tag, review):
    created = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id))

    await assert_fails(ErrorCodes.TAG_ENTITY_NOT_OWNER, service(tag_ctx).ReplaceTagByOwner(ctx=as_other_user(tag_ctx), entity=patch(created, review.id)))
    anonymous = dataclasses.replace(tag_ctx, user=None)
    await assert_fails(ErrorCodes.TAG_ENTITY_USER_REQUIRED, service(tag_ctx).ReplaceTagByOwner(ctx=anonymous, entity=patch(created, review.id)))
    assert (await service(tag_ctx).ReadById(ctx=tag_ctx, id=created.id)).tag_id == tag.id


@pytest.mark.asyncio
async def test_replace_keeps_original_owner_when_done_by_someone_else(tag_ctx, tag, review):
    created = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id))

    updated = await service(tag_ctx).ReplaceTag(ctx=as_other_user(tag_ctx), entity=patch(created, review.id))

    assert updated.tag_id == review.id
    assert updated.owner_id == TAG_TEST_USER_ID


@pytest.mark.asyncio
async def test_replace_rejects_invalid_input(tag_ctx, tag, review):
    created = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id))
    stale = created.lastchange - datetime.timedelta(days=1)
    unknown = types.SimpleNamespace(id=uuid.uuid4(), lastchange=created.lastchange)

    await assert_fails(ErrorCodes.TAG_ENTITY_CONFLICT, service(tag_ctx).ReplaceTag(ctx=tag_ctx, entity=patch(created, review.id, stale)))
    await assert_fails(ErrorCodes.TAG_ENTITY_TAG_NOT_FOUND, service(tag_ctx).ReplaceTag(ctx=tag_ctx, entity=patch(created, uuid.uuid4())))
    await assert_fails(ErrorCodes.TAG_ENTITY_INVALID_INPUT, service(tag_ctx).ReplaceTag(ctx=tag_ctx, entity=patch(created, None)))
    await assert_fails(ErrorCodes.TAG_ENTITY_NOT_FOUND, service(tag_ctx).ReplaceTag(ctx=tag_ctx, entity=patch(unknown, review.id)))


@pytest.mark.asyncio
@pytest.mark.parametrize('race', [False, True])
async def test_replace_rejects_duplicate(tag_ctx, tag, review, blind_first_select, race):
    """S race=True kolizi zachytí až unikátní omezení v databázi."""
    entity_id, entity_type_id = uuid.uuid4(), uuid.uuid4()
    first = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id, entity_id, entity_type_id))
    await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(review.id, entity_id, entity_type_id))
    if race:
        blind_first_select()

    await assert_fails(ErrorCodes.TAG_ENTITY_DUPLICATE, service(tag_ctx).ReplaceTag(ctx=tag_ctx, entity=patch(first, review.id)))

    # Session zůstala použitelná a původní řádek je beze změny.
    assert first.tag_id == tag.id
    await tag_ctx.session.commit()
    rows = await service(tag_ctx).ReadByEntity(ctx=tag_ctx, entity_id=entity_id)
    assert {row.tag_id for row in rows} == {tag.id, review.id}


@pytest.mark.asyncio
async def test_assign_race_returns_existing_assignment(tag_ctx, tag, blind_first_select):
    entity_id, entity_type_id = uuid.uuid4(), uuid.uuid4()
    first = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id, entity_id, entity_type_id))
    blind_first_select()

    second = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id, entity_id, entity_type_id))

    assert second.id == first.id
    await tag_ctx.session.commit()
    assert len(await service(tag_ctx).ReadByEntity(ctx=tag_ctx, entity_id=entity_id)) == 1


@pytest.mark.asyncio
async def test_assign_does_not_hide_other_integrity_errors(tag_ctx, tag):
    """Kolize primárního klíče není opakované přiřazení."""
    first = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment(tag.id))
    tag_ctx.session.expunge(first)
    clash = assignment(tag.id)
    clash.id = first.id

    with pytest.raises(IntegrityError):
        await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=clash)


@pytest.mark.asyncio
async def test_replace_in_group_allows_only_same_group_or_university(tag_ctx):
    group = uuid.uuid4()

    async def new_tag(scope):
        return await tag_ctx.Services.TagService.Create(ctx=tag_ctx, entity=TagModel(name='t', rbacobject_id=scope))

    row = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment((await new_tag(group)).id))
    for scope in (uuid.uuid4(), TAG_TEST_USER_ID):
        await assert_fails(ErrorCodes.TAG_ENTITY_OTHER_GROUP, service(tag_ctx).ReplaceTagInGroup(ctx=tag_ctx, entity=patch(row, (await new_tag(scope)).id)))
    await assert_fails(ErrorCodes.TAG_ENTITY_TAG_NOT_FOUND, service(tag_ctx).ReplaceTagInGroup(ctx=tag_ctx, entity=patch(row, uuid.uuid4())))

    for scope in (group, TAG_RBACOBJECT_ID, None):
        tag = await new_tag(scope)
        row = await service(tag_ctx).AssignTag(ctx=tag_ctx, entity=assignment((await new_tag(group)).id))
        assert (await service(tag_ctx).ReplaceTagInGroup(ctx=tag_ctx, entity=patch(row, tag.id))).tag_id == tag.id
