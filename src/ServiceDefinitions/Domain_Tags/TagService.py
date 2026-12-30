import dataclasses
import logging
import uuid

from sqlalchemy import and_, or_, select
from uoishelpers.dataloaders.IDLoader import IDLoader

from src.DBDefinitions import TagModel
from src.ServiceDefinitions.BaseService import ServiceExceptionWithCode
from src.ServiceDefinitions.Domain_Tags import ErrorCodes
from src.ServiceDefinitions.Domain_Tags.BaseTagService import BaseTagService
from src.ServiceDefinitions.Domain_Tags.TagAccess import TAG_RBACOBJECT_ID
from src.ServiceDefinitions.ServiceContext import ServiceContext

logger = logging.getLogger(__name__)

GROUP_QUERY = """query TagCleanupGroup($id: UUID!) {
  groupById(id: $id) { id created lastchange }
}"""


@dataclasses.dataclass(frozen=True)
class UserCleanup:
    """Kolik záznamů úklid po uživateli smazal."""

    user_id: uuid.UUID
    deleted_tags: int
    deleted_assignments: int


class TagService(BaseTagService[IDLoader[TagModel]]):
    """Definice tagů (název, popisek, barva, popis a typ z číselníku)."""

    NotFoundCode = ErrorCodes.TAG_NOT_FOUND
    ConflictCode = ErrorCodes.TAG_CONFLICT

    @classmethod
    async def getLoader(cls, ctx: ServiceContext) -> IDLoader[TagModel]:
        return ctx.loaders.TagModel

    @classmethod
    async def EnsureValid(cls, ctx: ServiceContext, entity) -> None:
        type_id = getattr(entity, 'type_id', None)
        if type_id and await ctx.loaders.TagTypeModel.load(type_id) is None:
            raise ServiceExceptionWithCode('Tag type not found', code=ErrorCodes.TAG_TYPE_REFERENCE_NOT_FOUND, location='TagService.EnsureValid')

    @classmethod
    def IsPersonal(cls, ctx: ServiceContext, row) -> bool:
        """Osobní tag přihlášeného uživatele: RBAC objektem je přímo on, ne skupina."""
        user_id = cls.CurrentUserId(ctx)
        return user_id is not None and row.rbacobject_id == user_id

    @classmethod
    async def EnsureCanDelete(cls, ctx: ServiceContext, row) -> None:
        if await cls.SelectBy(ctx.loaders.TagEntityModel, tag_id=row.id):
            raise ServiceExceptionWithCode('Tag is assigned to entities', code=ErrorCodes.TAG_HAS_ASSIGNMENTS, location='TagService.EnsureCanDelete')

    @classmethod
    async def DeleteWithAssignments(cls, ctx: ServiceContext, entity) -> None:
        """Smaže tag i s přiřazeními; označené entity zůstávají. Oprávnění musí zajistit volající."""
        row = await cls.EnsureFresh(ctx, entity)
        loader = ctx.loaders.TagEntityModel
        for assignment in await cls.LockBy(loader, loader.getModel().tag_id == row.id, for_delete=True):
            await loader.delete(assignment.id)
        return await cls.Delete(ctx=ctx, entity=entity)

    @classmethod
    async def UpdateByOwner(cls, ctx: ServiceContext, entity) -> TagModel:
        """Upraví osobní tag; smí pouze jeho vlastník."""
        if cls.CurrentUserId(ctx) is None:
            raise ServiceExceptionWithCode('User is not authenticated', code=ErrorCodes.TAG_USER_REQUIRED, location='TagService.UpdateByOwner')
        row = await cls.EnsureExists(ctx, entity.id)
        if not cls.IsPersonal(ctx, row):
            raise ServiceExceptionWithCode('Only the owner can change the tag', code=ErrorCodes.TAG_NOT_OWNER, location='TagService.UpdateByOwner')
        return await cls.Update(ctx=ctx, entity=entity)

    @classmethod
    async def EnsureNotGroup(cls, ctx: ServiceContext, id: uuid.UUID) -> None:
        """Osobní a skupinový tag se liší jen tím, čí je `rbacobject_id`; ID skupiny by smazalo její tagy."""
        location = 'TagService.EnsureNotGroup'
        not_user = ServiceExceptionWithCode('The id belongs to a group, not to a user', code=ErrorCodes.TAG_CLEANUP_NOT_USER, location=location)
        if id == TAG_RBACOBJECT_ID:
            raise not_user
        try:
            response = await ctx.ug_client(query=GROUP_QUERY, variables={'id': str(id)})
            if response.get('errors'):
                raise RuntimeError(response['errors'])
            group = response['data']['groupById']
        except Exception as e:
            logger.exception('Group check failed')
            raise ServiceExceptionWithCode('The user could not be verified', code=ErrorCodes.TAG_CLEANUP_UNVERIFIED, location=location) from e
        # Pro neexistující skupinu vrací UG „skořápku“ s vyplněným id, proto id samo nic nedokazuje.
        if group is not None and (group['created'] or group['lastchange']):
            raise not_user

    @classmethod
    async def CleanupUser(cls, ctx: ServiceContext, user_id: uuid.UUID) -> UserCleanup:
        """Uklidí po uživateli, který odešel. Oprávnění musí zajistit volající.

        Smaže jeho osobní tagy i s přiřazeními a jeho přiřazení s univerzitními tagy. Tagy skupin
        a přiřazení s nimi zůstávají, stará se o ně skupina.
        """
        await cls.EnsureNotGroup(ctx, user_id)
        tags, assignments = ctx.loaders.TagModel, ctx.loaders.TagEntityModel
        Tag, Assignment = tags.getModel(), assignments.getModel()
        university = select(Tag.id).where(or_(Tag.rbacobject_id.is_(None), Tag.rbacobject_id == TAG_RBACOBJECT_ID))

        async with tags.session.begin_nested():
            personal = await cls.LockBy(tags, Tag.rbacobject_id == user_id, for_delete=True)
            rows = await cls.LockBy(
                assignments,
                or_(
                    Assignment.tag_id.in_([tag.id for tag in personal]),
                    and_(Assignment.owner_id == user_id, Assignment.tag_id.in_(university)),
                ),
                for_delete=True,
            )
            for row in rows:
                await assignments.delete(row.id)
            for tag in personal:
                await tags.delete(tag.id)
        return UserCleanup(user_id=user_id, deleted_tags=len(personal), deleted_assignments=len(rows))
