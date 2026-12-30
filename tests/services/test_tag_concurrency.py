"""Souběžné změny tagů nad PostgreSQL; SQLite zámky řádků nemá, proto tu nestačí."""

import asyncio
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import delete

from src.Dataloaders import LoaderMap
from src.DBDefinitions import TagEntityModel, TagModel
from src.ServiceDefinitions.BaseService import ServiceExceptionWithCode
from src.ServiceDefinitions.Domain_Tags import ErrorCodes
from src.ServiceDefinitions.Domain_Tags.TagEntityService import TagEntityService
from src.ServiceDefinitions.Domain_Tags.TagService import TagService
from src.ServiceDefinitions.ServiceContext import ServiceContext

USER = {'id': str(uuid.uuid4())}
HOLD = 0.2  # jak dlouho nechá požadavek transakci otevřenou, aby se ostatní stihly potkat


@pytest_asyncio.fixture
async def request_(explicit_database_runtime):
    """Spustí operaci jako samostatný požadavek: vlastní session, commit jen po úspěchu."""

    async def run(operation, hold=HOLD, started: asyncio.Event | None = None):
        async with explicit_database_runtime.session() as session:
            try:
                result = await operation(ServiceContext(loaders=LoaderMap(session), user=USER, session=session))
                if started:
                    started.set()
                await asyncio.sleep(hold)
                await session.commit()
                return result
            except ServiceExceptionWithCode as e:
                await session.rollback()
                return e.code

    return run


@pytest_asyncio.fixture
async def tag(request_, explicit_database_runtime):
    row = await request_(lambda ctx: TagService.Create(ctx=ctx, entity=TagModel(name='pytest-concurrency')), hold=0)
    yield row
    async with explicit_database_runtime.session() as session:
        await session.execute(delete(TagEntityModel).where(TagEntityModel.tag_id == row.id))
        await session.execute(delete(TagModel).where(TagModel.id == row.id))
        await session.commit()


def update(tag, label):
    return lambda ctx: TagService.Update(ctx=ctx, entity=TagModel(id=tag.id, lastchange=tag.lastchange, label=label))


def remove(tag):
    return lambda ctx: TagService.Delete(ctx=ctx, entity=TagModel(id=tag.id, lastchange=tag.lastchange))


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_only_one_of_simultaneous_updates_succeeds(request_, tag):
    labels = [f'label {i}' for i in range(4)]
    results = await asyncio.gather(*(request_(update(tag, label)) for label in labels))
    winners = [i for i, result in enumerate(results) if result != ErrorCodes.TAG_CONFLICT]
    assert len(winners) == 1, results
    stored = await request_(lambda ctx: TagService.SelectBy(ctx.loaders.TagModel, id=tag.id), hold=0)
    assert stored[0].label == labels[winners[0]]


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_delete_does_not_discard_simultaneous_update(request_, tag):
    started = asyncio.Event()
    change = asyncio.create_task(request_(update(tag, 'new'), started=started))
    await started.wait()
    assert await request_(remove(tag)) == ErrorCodes.TAG_CONFLICT
    assert (await change).label == 'new'


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_delete_sees_simultaneous_assignment(request_, tag):
    started = asyncio.Event()
    entity = TagEntityModel(entity_id=uuid.uuid4(), entity_type_id=uuid.uuid4(), tag_id=tag.id)
    assign = asyncio.create_task(request_(lambda ctx: TagEntityService.AssignTag(ctx=ctx, entity=entity), started=started))
    await started.wait()
    assert await request_(remove(tag)) == ErrorCodes.TAG_HAS_ASSIGNMENTS
    assert (await assign).tag_id == tag.id


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_waiting_for_lock_is_limited_and_does_not_block_others(request_, tag, monkeypatch):
    monkeypatch.setattr(TagService, 'LockTimeout', '150ms')
    started = asyncio.Event()
    slow = asyncio.create_task(request_(update(tag, 'slow'), hold=0.6, started=started))
    await started.wait()
    waiting = asyncio.create_task(request_(update(tag, 'late')))
    await asyncio.sleep(0.05)
    # Čekající požadavek nesmí držet zámek loaderů, jinak by se zastavil celý server.
    await asyncio.wait_for(request_(lambda ctx: TagService.SelectBy(ctx.loaders.TagModel, id=tag.id), hold=0), timeout=0.09)
    assert await waiting == ErrorCodes.TAG_CONFLICT
    assert (await slow).label == 'slow'
