"""Oprávnění domény Tags (typy tagů a definice tagů).

TAG_ADMIN_ROLETYPE_ID
    Typ role „administrátor“ z UG, která spravuje celou doménu Tags. Uživatel ji musí mít na RBAC objektu
    TAG_RBACOBJECT_ID, tj. na skupině „Univerzita“. Porovnává se ID, protože název jde v UG změnit.

TAG_RBACOBJECT_ID
    RBAC objekt, vůči kterému se autorizuje správce celé domény. Patří k němu typy tagů a také tagy,
    u kterých se při vytvoření nezvolila jiná skupina. Číselník nemá patřit konkrétnímu uživateli (např. tomu, kdo záznam
    založil), ale má být sdílený celou organizací, proto je RBAC objektem kořenová skupina
    „Univerzita“ z UG (viz demo data systemdata.hk2026.json, group id d75d64a4-...).

TagRbacProviderExtension
    Poskytuje resolveru `rbacobject_id` = TAG_RBACOBJECT_ID pro insert, update i delete.
    Nebere ho z `db_row`, protože seedované záznamy mají `rbacobject_id` NULL a standardní
    RbacProviderExtension by pak role ověřoval vůči id samotného tagu.

TagGroupRbacProviderExtension
    Poskytuje resolveru `rbacobject_id` skupiny, ke které tag patří: při insertu ze vstupu, jinak
    z `db_row`. Není-li skupina uvedená, použije se TAG_RBACOBJECT_ID.

TagEntityRbacProviderExtension
    Totéž pro přiřazení: rozhoduje skupina tagu, který je v něm použitý.

get_tag_access
    Zjistí práva přihlášeného uživatele (TagAccess): roli na Univerzitě a členství ve skupinách z UG.
    Nejde-li členství ověřit, operace skončí chybou, práva se nikdy neodhadují.

is_tag_admin
    Má uživatel mezi rolemi platnou roli správce? UG vrací i role, které už skončily nebo ještě nezačaly.

TagAccessExtension
    Pustí dál jen toho, komu to dovolí zadané pravidlo TagAccess vůči `rbacobject_id` tagu.

UsableTagExtension
    Přiřadit jde jen tag, který uživatel vidí; skrytý tag se chová jako neexistující.
"""

import asyncio
import datetime
import logging
import typing
import uuid

import strawberry
from uoishelpers.gqlpermissions.RbacProviderExtension import RbacProviderExtension
from uoishelpers.gqlpermissions.TwoStageGenericBaseExtension import TwoStageGenericBaseExtension
from uoishelpers.gqlpermissions.UserRoleProviderExtension import UserRoleProviderExtension

from src.ServiceDefinitions.BaseService import ServiceExceptionWithCode
from src.ServiceDefinitions.Domain_Tags import ErrorCodes
from src.ServiceDefinitions.Domain_Tags.TagAccess import TAG_RBACOBJECT_ID, TagAccess, VisibleTagLoader

logger = logging.getLogger(__name__)

TAG_ADMIN_ROLETYPE_ID = uuid.UUID('ced46aa4-3217-4fc1-b79d-f6be7d21c6b6')


class TagRbacProviderExtension(RbacProviderExtension):
    """RbacProviderExtension s pevným RBAC objektem domény Tags (skupina Univerzita)."""

    async def provide_rbac_object_id(self, source, info: strawberry.types.Info, *args, **kwargs):
        return TAG_RBACOBJECT_ID


class TagGroupRbacProviderExtension(RbacProviderExtension):
    """RbacProviderExtension se skupinou konkrétního tagu; bez skupiny platí Univerzita."""

    async def provide_rbac_object_id(self, source, info: strawberry.types.Info, *args, **kwargs):
        # Existující tag má vždy přednost před vstupem, aby si klient nemohl zvolit skupinu, vůči které se ověří.
        tag = kwargs['db_row'] if 'db_row' in kwargs else kwargs.get('tag')
        return getattr(tag, 'rbacobject_id', None) or TAG_RBACOBJECT_ID


class TagEntityRbacProviderExtension(RbacProviderExtension):
    """RbacProviderExtension pro přiřazení: skupina jeho tagu; bez skupiny platí Univerzita."""

    async def provide_rbac_object_id(self, source, info: strawberry.types.Info, *args, **kwargs):
        tag_id = kwargs['db_row'].tag_id
        tag = await info.loaders.TagModel.load(tag_id) if tag_id else None
        return getattr(tag, 'rbacobject_id', None) or TAG_RBACOBJECT_ID


# Platnost filtruje UG přes `where`. Pole `valid` se nečte: u členství bez dat od/do vrací false,
# přestože je filtr považuje za platné.
USER_GROUPS_QUERY = """query TagUserGroups {
  me {
    id
    memberships(where: {valid: {_eq: true}}, limit: 1000) { groupId }
  }
}"""


async def _load_group_ids(info: strawberry.types.Info) -> frozenset[uuid.UUID]:
    """Skupiny, jejichž platným členem je přihlášený uživatel."""
    try:
        response = await info.context['ug_client'](query=USER_GROUPS_QUERY, variables={})
        return frozenset(uuid.UUID(str(row['groupId'])) for row in response['data']['me']['memberships'])
    except Exception as e:
        logger.exception('Group membership check failed')
        raise ServiceExceptionWithCode('group membership could not be verified', code=ErrorCodes.TAG_MEMBERSHIP_UNKNOWN, location='get_tag_access') from e


def _utc(value: str) -> datetime.datetime:
    """UG posílá časy bez zóny a rozumí jimi UTC."""
    parsed = datetime.datetime.fromisoformat(value)
    return parsed.replace(tzinfo=datetime.UTC) if parsed.tzinfo is None else parsed


def is_tag_admin(roles: list[dict]) -> bool:
    now = datetime.datetime.now(datetime.UTC)
    return any(
        str(role['roletype']['id']) == str(TAG_ADMIN_ROLETYPE_ID)
        and (not role.get('startdate') or _utc(role['startdate']) <= now)
        and (not role.get('enddate') or now <= _utc(role['enddate']))
        for role in roles
        if role.get('roletype')
    )


async def _load_tag_access(info: strawberry.types.Info, user_id: uuid.UUID) -> TagAccess:
    roles = await UserRoleProviderExtension.resolve_user_roles(info=info, rbacobject_id=TAG_RBACOBJECT_ID)
    if is_tag_admin(roles):
        return TagAccess(user_id=user_id, is_admin=True)
    return TagAccess(user_id=user_id, group_ids=await _load_group_ids(info))


async def get_tag_access(info: strawberry.types.Info) -> TagAccess:
    """Práva přihlášeného uživatele k tagům; v rámci jedné operace se UG ptá jen jednou."""
    ctx = info.ServiceCtx
    user_id = ctx.Services.TagService.CurrentUserId(ctx)
    if user_id is None:
        return TagAccess()
    key = ('tag_access', user_id)
    if key not in ctx.cache:
        ctx.cache[key] = asyncio.ensure_future(_load_tag_access(info, user_id))
    return await ctx.cache[key]


def only_admin(access: TagAccess, rbacobject_id: uuid.UUID) -> bool:
    """Pravidlo pro TagAccessExtension: jen správce, bez ohledu na to, komu tag patří."""
    return access.is_admin


class TagAccessExtension(TwoStageGenericBaseExtension):
    """Pustí dál, jen když `rule(access, rbacobject_id)` platí."""

    def __init__(self, *, rule: typing.Callable[[TagAccess, uuid.UUID], bool]):
        self.rule = rule
        super().__init__()

    async def resolve_async(self, next_, source, info: strawberry.types.Info, *args, **kwargs):
        input_data = next((kwargs[name] for name in ('tag', 'tag_type', 'tag_entity', 'user') if name in kwargs), None)
        try:
            access = await get_tag_access(info)
        except ServiceExceptionWithCode as e:
            return self.return_error(info=info, message=str(e), code=e.code, input_data=input_data)
        if not self.rule(access, kwargs['rbacobject_id']):
            return self.return_error(info=info, message='you are not authorized', code='7c40f2ab-18de-4596-b3e7-a9d6015c8f24', input_data=input_data)
        return await next_(source, info, *args, **kwargs)


class UsableTagExtension(TwoStageGenericBaseExtension):
    """Ověří, že uživatel vidí tag ze vstupu `tag_entity.tag_id`."""

    async def resolve_async(self, next_, source, info: strawberry.types.Info, *args, **kwargs):
        tag_entity = kwargs['tag_entity']
        try:
            tag = await VisibleTagLoader(info.loaders, lambda: get_tag_access(info)).load(tag_entity.tag_id)
        except ServiceExceptionWithCode as e:
            return self.return_error(info=info, message=str(e), code=e.code, input_data=tag_entity)
        if tag is None:
            return self.return_error(info=info, message='Tag not found', code=ErrorCodes.TAG_ENTITY_TAG_NOT_FOUND, input_data=tag_entity)
        return await next_(source, info, *args, **kwargs)
