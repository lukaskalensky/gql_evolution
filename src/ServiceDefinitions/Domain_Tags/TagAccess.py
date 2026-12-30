"""Pravidla, kdo smí vidět, použít a měnit tagy a jejich přiřazení.

Tag má podle `rbacobject_id` jeden ze tří druhů:
    univerzitní  RBAC objekt Univerzity nebo prázdná hodnota; vidí ho každý přihlášený, mění administrátor
    skupinový    ID skupiny z UG; vidí ho a mění její členové
    osobní       ID uživatele (i ten je v UG RBAC objektem); vidí ho a mění jen on
Administrátor vidí a smí všechno.
"""

import dataclasses
import typing
import uuid

import sqlalchemy
from uoishelpers.dataloaders.IDLoader import prepareSelect

# Kořenová skupina „Univerzita“ z UG.
TAG_RBACOBJECT_ID = uuid.UUID('d75d64a4-bf5f-43c5-9c14-8fda7aff6c09')


@dataclasses.dataclass(frozen=True)
class TagAccess:
    """Práva jednoho uživatele k tagům; platí po dobu jedné GraphQL operace."""

    user_id: uuid.UUID | None = None
    is_admin: bool = False
    group_ids: frozenset[uuid.UUID] = frozenset()

    @property
    def own_scope(self) -> frozenset[uuid.UUID]:
        """RBAC objekty, jejichž tagy uživatel spravuje. Členství v Univerzitě práva nedává."""
        own = {self.user_id} if self.user_id else set()
        return frozenset((self.group_ids | own) - {TAG_RBACOBJECT_ID})

    def owns(self, rbacobject_id) -> bool:
        """Jde o osobní tag tohoto uživatele?"""
        return self.user_id is not None and rbacobject_id == self.user_id

    def can_edit(self, rbacobject_id) -> bool:
        return self.is_admin or rbacobject_id in self.own_scope

    def can_see(self, rbacobject_id) -> bool:
        return rbacobject_id in (None, TAG_RBACOBJECT_ID) or self.can_edit(rbacobject_id)

    def visible_tags(self, TagModel):
        """Totéž co can_see jako podmínka do SQL."""
        if self.is_admin:
            return sqlalchemy.true()
        return sqlalchemy.or_(TagModel.rbacobject_id.is_(None), TagModel.rbacobject_id.in_([TAG_RBACOBJECT_ID, *self.own_scope]))


class _VisibleLoader:
    """Loader pro GraphQL vrstvu, který vrací jen řádky viditelné přihlášenému uživateli.

    Skrytý řádek se chová, jako by neexistoval. Záměrně nabízí jen čtení, které GraphQL vrstva
    používá; jiné metody původního loaderu by filtr obešly. Služby pracují s původním loaderem.
    """

    def __init__(self, loaders, get_access: typing.Callable[[], typing.Awaitable[TagAccess]]):
        self.loaders = loaders
        self.get_access = get_access

    @property
    def inner(self):
        raise NotImplementedError

    async def is_visible(self, access: TagAccess, row) -> bool:
        raise NotImplementedError

    def visible(self, access: TagAccess):
        raise NotImplementedError

    async def load(self, id):
        row = await self.inner.load(id)
        if row is None:
            return None
        return row if await self.is_visible(await self.get_access(), row) else None

    async def page(self, skip=0, limit=10, where=None, orderby=None, desc=None, extendedfilter=None):
        # Filtr musí být v SQL, jinak by stránky měly díry a počet řádků by prozradil skryté záznamy.
        model = self.inner.getModel()
        if where is None:
            statement = sqlalchemy.select(model).filter_by(**(extendedfilter or {}))
        else:
            statement = prepareSelect(model, where, extendedfilter)
        statement = statement.where(self.visible(await self.get_access())).offset(skip).limit(limit)
        column = getattr(model, orderby, None) if orderby else None
        if column is not None:
            statement = statement.order_by(column.desc() if desc else column.asc())
        return await self.inner.execute_select(statement)


class VisibleTagLoader(_VisibleLoader):
    @property
    def inner(self):
        return self.loaders.TagModel

    async def is_visible(self, access: TagAccess, row) -> bool:
        return access.can_see(row.rbacobject_id)

    def visible(self, access: TagAccess):
        return access.visible_tags(self.inner.getModel())


class VisibleTagEntityLoader(_VisibleLoader):
    """Přiřazení vidí ten, kdo vidí jeho tag, a vždy jeho vlastník (i po odchodu ze skupiny)."""

    @property
    def inner(self):
        return self.loaders.TagEntityModel

    async def is_visible(self, access: TagAccess, row) -> bool:
        if access.is_admin or access.owns(row.owner_id):
            return True
        tag = await self.loaders.TagModel.load(row.tag_id) if row.tag_id else None
        return tag is not None and access.can_see(tag.rbacobject_id)

    def visible(self, access: TagAccess):
        if access.is_admin:
            return sqlalchemy.true()
        TagEntityModel, TagModel = self.inner.getModel(), self.loaders.TagModel.getModel()
        by_tag = TagEntityModel.tag_id.in_(sqlalchemy.select(TagModel.id).where(access.visible_tags(TagModel)))
        return by_tag if access.user_id is None else sqlalchemy.or_(by_tag, TagEntityModel.owner_id == access.user_id)
