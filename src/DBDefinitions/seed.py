from __future__ import annotations

import os
import uuid

from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import NoInspectionAvailable

from uoishelpers.dataloaders import readJsonFile
from uoishelpers.feeders import ImportModels

from src.DBDefinitions import BaseDBModel
from src.common.features import is_table_enabled
from src.DBDefinitions.Domain_Events.EventTypeModel import EventTypeModel


DEFAULT_EVENT_TYPES = (
    {
        'id': uuid.UUID('11111111-1111-1111-1111-111111111111'),
        'name': 'Událost',
        'name_en': 'Event',
    },
    {
        'id': uuid.UUID('22222222-2222-2222-2222-222222222222'),
        'name': 'Schůzka',
        'name_en': 'Meeting',
    },
)

def is_sqlalchemy_model(cls: type) -> bool:
    """Return True only for SQLAlchemy mapped model classes."""
    try:
        mapper = sa_inspect(cls, raiseerr=False)
        return mapper is not None
    except NoInspectionAvailable:
        return False
    
get_demodata = lambda :readJsonFile(jsonFileName="./systemdata.json")

async def init_database_data(session: AsyncSession, get_demodata=get_demodata) -> None:
    """Idempotent seed hook for application startup.

    Keep this function small and explicit. It is called once from
    DatabaseRuntime.start(), after metadata.create_all().
    """

    json_data = get_demodata()

    Models = [
        mapper.class_
        for mapper in BaseDBModel.registry.mappers
        if is_sqlalchemy_model(mapper.class_)
    ]

    ModelNames = [Model.__name__ for Model in Models]

    TypeNames = [
        Model.__name__
        for Model in Models
        if Model.__name__.endswith("TypeModel")
    ]

    isDemo = os.environ.get("DEMODATA", None) in ["True", "true", True]

    ModelNamesToImport = ModelNames if isDemo else TypeNames

    print(
        f"Importing models: (isDemo = {isDemo})\n{ModelNamesToImport}",
        flush=True,
    )

    ModelsToImport = [
        Model
        for Model in Models
        if Model.__name__ in ModelNamesToImport
        and is_sqlalchemy_model(Model)
        and hasattr(Model, "__tablename__")
        and is_table_enabled(Model.__tablename__)
    ]
    # Poradi mapperu v registru nerespektuje cizi klice (a neni ani zarucene).
    # Importujeme proto podle metadata.sorted_tables: rodicovske tabulky (tagtypes)
    # pred zavislymi (tags -> tag_entities), jinak insert selze na FK constraint.
    table_order = {table.name: index for index, table in enumerate(BaseDBModel.metadata.sorted_tables)}
    ModelsToImport.sort(key=lambda Model: table_order.get(Model.__tablename__, len(table_order)))
    table_names = [Model.__tablename__ for Model in ModelsToImport]
    modelIndex = dict((DBModel.__tablename__, DBModel) for DBModel in ModelsToImport)
    print(f"Models to import: {ModelsToImport}\nTable names: {table_names}\nModel index: {modelIndex}", flush=True)

    from sqlalchemy.ext.asyncio import async_sessionmaker
    session_factory_inner = async_sessionmaker(session.bind, expire_on_commit=False, class_=AsyncSession)
    @asynccontextmanager
    async def session_maker():
        async with session_factory_inner() as s:
            yield s

    await ImportModels(session_maker, ModelsToImport, json_data)

    print("Data initialized", flush=True)


if __name__ == "__main__":
    import asyncio
    from src.DBDefinitions import startEngine, ComposeConnectionString

    async def _main():
        conn_str = ComposeConnectionString()
        session_maker = await startEngine(conn_str, makeUp=True)
        async with session_maker() as session:
            await init_database_data(session)

    asyncio.run(_main())