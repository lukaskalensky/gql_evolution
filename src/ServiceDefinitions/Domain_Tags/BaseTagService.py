import typing

from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from src.ServiceDefinitions.BaseService import BaseService, T, ServiceExceptionWithCode
from src.ServiceDefinitions.ServiceContext import ServiceContext


# lock_not_available, deadlock_detected
LOCK_ERRORS = ('55P03', '40P01')


class BaseTagService(BaseService[T]):
    """Společný základ služeb domény Tags: kódované chyby, kontrola lastchange a doménová pravidla."""

    NotFoundCode: str = None
    ConflictCode: str = None
    LockTimeout = '3s'

    @classmethod
    async def SelectBy(cls, loader, **filters) -> list[typing.Any]:
        """Vrátí vždy čerstvé řádky; filter_by s jedním klíčem by vracel výsledky z cache session."""
        return await loader.execute_select(select(loader.getModel()).filter_by(**filters))

    @classmethod
    async def EnsureExists(cls, ctx: ServiceContext, id) -> typing.Any:
        row = await cls.ReadById(ctx=ctx, id=id)
        if row is None:
            raise ServiceExceptionWithCode('Entity not found', code=cls.NotFoundCode, location=cls.__name__)
        return row

    @classmethod
    async def LimitLockWaiting(cls, session) -> None:
        """Do konce transakce omezí čekání na cizí zámky, aby se požadavky nemohly zablokovat navzájem."""
        if session.get_bind().dialect.name == 'postgresql':
            await session.execute(text(f"SET LOCAL lock_timeout = '{cls.LockTimeout}'"))

    @classmethod
    async def LockBy(cls, loader, *conditions, for_delete: bool = False) -> list[typing.Any]:
        """Zamkne řádky do konce transakce a vrátí jejich aktuální stav z databáze.

        Nejde přes metody loaderu: ty drží zámek společný pro celý proces a čekání na řádek by
        zastavilo i požadavek, na který se čeká. `for_delete` navíc zablokuje nové odkazy na řádek.
        """
        model = loader.getModel()
        statement = select(model).where(*conditions).order_by(model.id).with_for_update(key_share=not for_delete)
        try:
            async with loader.session.begin_nested():
                await cls.LimitLockWaiting(loader.session)
                return list(await loader.session.scalars(statement, execution_options={'populate_existing': True}))
        except DBAPIError as e:
            if getattr(e.orig, 'sqlstate', None) in LOCK_ERRORS:
                raise ServiceExceptionWithCode('Entity is being changed by someone else', code=cls.ConflictCode, location=cls.__name__) from e
            raise

    @classmethod
    async def LockRow(cls, ctx: ServiceContext, id, for_delete: bool = False) -> typing.Any:
        loader = await cls.getLoader(ctx)
        rows = await cls.LockBy(loader, loader.getModel().id == id, for_delete=for_delete)
        if not rows:
            raise ServiceExceptionWithCode('Entity not found', code=cls.NotFoundCode, location=cls.__name__)
        return rows[0]

    @classmethod
    async def EnsureValid(cls, ctx: ServiceContext, entity) -> None:
        """Doménová kontrola vstupu před zápisem; potomci ji podle potřeby přepisují."""

    @classmethod
    async def EnsureCanDelete(cls, ctx: ServiceContext, row) -> None:
        """Doménová kontrola před smazáním; potomci ji podle potřeby přepisují."""

    @classmethod
    async def Create(cls, ctx: ServiceContext, entity, extraAttributes=None) -> typing.Any:
        await cls.EnsureValid(ctx, entity)
        return await super().Create(ctx=ctx, entity=entity, extraAttributes=extraAttributes)

    @classmethod
    async def Update(cls, ctx: ServiceContext, entity, extraValues=None) -> typing.Any:
        # Zámek drží řádek až do commitu, takže ze dvou souběžných změn se stejným lastchange projde jen jedna.
        # Loader pak lastchange porovnává se zamčeným řádkem ze session, proto na něj musí zůstat odkaz.
        row = await cls.LockRow(ctx, entity.id)  # noqa: F841
        await cls.EnsureValid(ctx, entity)
        result = await super().Update(ctx=ctx, entity=entity, extraValues=extraValues)
        if result is None:
            raise ServiceExceptionWithCode('Entity was changed by someone else', code=cls.ConflictCode, location=cls.__name__)
        return result

    @classmethod
    async def EnsureFresh(cls, ctx: ServiceContext, entity) -> typing.Any:
        """Zamkne řádek před smazáním a vrátí ho; lastchange se porovnává, pokud ho volající předal (GraphQL vstup ho vyžaduje)."""
        row = await cls.LockRow(ctx, entity.id, for_delete=True)
        lastchange = getattr(entity, 'lastchange', None)
        if lastchange is not None and lastchange != row.lastchange:
            raise ServiceExceptionWithCode('Entity was changed by someone else', code=cls.ConflictCode, location=cls.__name__)
        return row

    @classmethod
    async def Delete(cls, ctx: ServiceContext, entity) -> typing.Any:
        row = await cls.EnsureFresh(ctx, entity)
        await cls.EnsureCanDelete(ctx, row)
        return await super().Delete(ctx=ctx, entity=entity)
