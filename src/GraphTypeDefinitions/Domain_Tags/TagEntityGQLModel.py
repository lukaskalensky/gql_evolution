import datetime
import typing

import strawberry
from uoishelpers.gqlpermissions.LoadDataExtension import LoadDataExtension
from uoishelpers.resolvers import (
    DeleteError,
    InsertError,
    InputModelMixin,
    PageResolver,
    ScalarResolver,
    UpdateError,
    createInputs2,
)

from src.GraphTypeDefinitions.ApplicationInfo import ApplicationInfo
from src.GraphTypeDefinitions.BaseGQLModel import BaseGQLModel, IDType
from src.GraphTypeDefinitions.OnlyForAuthentized import OnlyForAuthentized
from src.ServiceDefinitions.Domain_Tags.TagAccess import TagAccess, VisibleTagEntityLoader
from src.ServiceDefinitions.Domain_Tags.TaggableEntities import TAGGABLE_ENTITIES

from .permissions import TagAccessExtension, TagEntityRbacProviderExtension, TagRbacProviderExtension, UsableTagExtension, get_tag_access, only_admin

TagGQLModel = typing.Annotated['TagGQLModel', strawberry.lazy('.TagGQLModel')]
UserGQLModel = typing.Annotated['UserGQLModel', strawberry.lazy('src.GraphTypeDefinitions.Domain_UG.UserGQLModel')]


@createInputs2
class TagEntityInputFilter:
    id: IDType
    entity_id: IDType
    entity_type_id: IDType
    tag_id: IDType
    owner_id: IDType


@strawberry.federation.type(keys=['id'], description='Assignment of a tag to an entity of the information system, owned by the user who assigned it')
class TagEntityGQLModel(BaseGQLModel):
    LoaderName = 'TagEntityModel'

    @classmethod
    def getLoader(cls, info: ApplicationInfo) -> VisibleTagEntityLoader:
        """Všechna čtení přes GraphQL vrací jen záznamy, které uživatel smí vidět."""
        return VisibleTagEntityLoader(info.loaders, lambda: get_tag_access(info))

    @classmethod
    async def resolve_reference(cls, info: ApplicationInfo, id: IDType, **otherData):
        """Skrytý záznam vrací null, stejně jako neexistující."""
        return await cls.load_by_id(info=info, id=id)

    entity_id: typing.Optional[IDType] = strawberry.field(default=None, description='Tagged entity id', permission_classes=[OnlyForAuthentized])
    entity_type_id: typing.Optional[IDType] = strawberry.field(default=None, description='Tagged entity type id', permission_classes=[OnlyForAuthentized])
    tag_id: typing.Optional[IDType] = strawberry.field(default=None, description='Assigned tag id', permission_classes=[OnlyForAuthentized])
    owner_id: typing.Optional[IDType] = strawberry.field(default=None, description='Owner of the assignment', permission_classes=[OnlyForAuthentized])

    tag: typing.Optional[TagGQLModel] = strawberry.field(description='Assigned tag', permission_classes=[OnlyForAuthentized], resolver=ScalarResolver[TagGQLModel](fkey_field_name='tag_id'))
    owner: typing.Optional[UserGQLModel] = strawberry.field(description='Owner of the assignment', permission_classes=[OnlyForAuthentized], resolver=ScalarResolver[UserGQLModel](fkey_field_name='owner_id'))


@strawberry.interface(description='TagEntity queries')
class TagEntityQuery:
    tag_entity_by_id: typing.Optional[TagEntityGQLModel] = strawberry.field(description='Get a tag assignment by id', permission_classes=[OnlyForAuthentized], resolver=TagEntityGQLModel.load_by_id)
    tag_entity_page: typing.List[TagEntityGQLModel] = strawberry.field(description='Get a page of tag assignments (filter by entityId to get tags of an entity)', permission_classes=[OnlyForAuthentized], resolver=PageResolver[TagEntityGQLModel](whereType=TagEntityInputFilter))


@strawberry.input(description='Input type for assigning a tag to an entity; owner is the current user')
class TagEntityInsertGQLModel(InputModelMixin):
    getLoader = TagEntityGQLModel.getLoader

    id: typing.Optional[IDType] = strawberry.field(description='Client generated id', default=None)
    entity_id: IDType = strawberry.field(description='Tagged entity id')
    entity_type_id: IDType = strawberry.field(description='Tagged entity type id, one of: ' + ', '.join(f'{entity.type_id} ({entity.name})' for entity in TAGGABLE_ENTITIES.values()))
    tag_id: IDType = strawberry.field(description='Assigned tag id')
    createdby_id: strawberry.Private[IDType] = None
    rbacobject_id: strawberry.Private[IDType] = None


@strawberry.input(description='Input type for replacing the tag of an assignment; tagged entity and owner cannot be changed')
class TagEntityUpdateGQLModel:
    id: IDType = strawberry.field(description='Tag assignment id')
    lastchange: datetime.datetime = strawberry.field(description='Timestamp')
    tag_id: IDType = strawberry.field(description='New tag id')
    changedby_id: strawberry.Private[IDType] = None


@strawberry.input(description='Input type for removing a tag assignment')
class TagEntityDeleteGQLModel:
    id: IDType = strawberry.field(description='Tag assignment id')
    lastchange: datetime.datetime = strawberry.field(description='Last change')


@strawberry.interface(description='TagEntity mutations')
class TagEntityMutation:
    @strawberry.mutation(
        description='Assign a tag to an entity on behalf of the current user (idempotent for the same user)',
        permission_classes=[OnlyForAuthentized],
        extensions=[UsableTagExtension[InsertError, TagEntityGQLModel]()],
    )
    async def tag_entity_assign(self, info: ApplicationInfo, tag_entity: TagEntityInsertGQLModel) -> typing.Union[TagEntityGQLModel, InsertError[TagEntityGQLModel]]:
        service = info.ServiceCtx.Services.TagEntityService
        return await service.ExecuteServiceMethod(
            service.AssignTag(ctx=info.ServiceCtx, entity=tag_entity),
            Error=service.CreateErrorCallback(ErrorClass=InsertError[TagEntityGQLModel], code='97ff685e-7a05-4cc4-8095-b519e932dc33', location='tag_entity_assign', _input=tag_entity),
            OK=TagEntityGQLModel.from_dataclass,
        )

    @strawberry.mutation(
        description='Remove a tag assignment; allowed only for its owner',
        permission_classes=[OnlyForAuthentized],
        extensions=[LoadDataExtension[DeleteError, TagEntityGQLModel]()],
    )
    async def tag_entity_unassign(self, info: ApplicationInfo, tag_entity: TagEntityDeleteGQLModel, db_row: typing.Any) -> typing.Optional[DeleteError[TagEntityGQLModel]]:
        service = info.ServiceCtx.Services.TagEntityService
        return await service.ExecuteServiceMethod(
            service.UnassignTag(ctx=info.ServiceCtx, entity=tag_entity),
            Error=service.CreateErrorCallback(ErrorClass=DeleteError[TagEntityGQLModel], code='ee72e16e-0300-4f92-afb3-616acffa5b47', location='tag_entity_unassign', _input=tag_entity, _entity=TagEntityGQLModel.from_dataclass(db_row)),
            OK=lambda result: None,
        )

    @strawberry.mutation(
        description='Replace the tag of an assignment; allowed only for its owner',
        permission_classes=[OnlyForAuthentized],
        extensions=[UsableTagExtension[UpdateError, TagEntityGQLModel](), LoadDataExtension[UpdateError, TagEntityGQLModel]()],
    )
    async def tag_entity_update(self, info: ApplicationInfo, tag_entity: TagEntityUpdateGQLModel, db_row: typing.Any) -> typing.Union[TagEntityGQLModel, UpdateError[TagEntityGQLModel]]:
        service = info.ServiceCtx.Services.TagEntityService
        return await service.ExecuteServiceMethod(
            service.ReplaceTagByOwner(ctx=info.ServiceCtx, entity=tag_entity),
            Error=service.CreateErrorCallback(ErrorClass=UpdateError[TagEntityGQLModel], code='b84c0d6e-52f7-4a39-9e1b-7d30c6a4f218', location='tag_entity_update', _input=tag_entity, _entity=TagEntityGQLModel.from_dataclass(db_row)),
            OK=TagEntityGQLModel.from_dataclass,
        )

    @strawberry.mutation(
        description='Replace the tag of any assignment; requires the tag administrator role',
        permission_classes=[OnlyForAuthentized],
        extensions=[
            TagAccessExtension[UpdateError, TagEntityGQLModel](rule=only_admin),
            TagRbacProviderExtension[UpdateError, TagEntityGQLModel](),
            LoadDataExtension[UpdateError, TagEntityGQLModel](),
        ],
    )
    async def tag_entity_update_by_admin(self, info: ApplicationInfo, tag_entity: TagEntityUpdateGQLModel, db_row: typing.Any, rbacobject_id: IDType) -> typing.Union[TagEntityGQLModel, UpdateError[TagEntityGQLModel]]:
        service = info.ServiceCtx.Services.TagEntityService
        return await service.ExecuteServiceMethod(
            service.ReplaceTag(ctx=info.ServiceCtx, entity=tag_entity),
            Error=service.CreateErrorCallback(ErrorClass=UpdateError[TagEntityGQLModel], code='0e97a3d1-c648-4f5b-8b72-f15d29e60c84', location='tag_entity_update_by_admin', _input=tag_entity, _entity=TagEntityGQLModel.from_dataclass(db_row)),
            OK=TagEntityGQLModel.from_dataclass,
        )

    @strawberry.mutation(
        description='Remove any tag assignment (e.g. of a user who left); requires the tag administrator role',
        permission_classes=[OnlyForAuthentized],
        extensions=[
            TagAccessExtension[DeleteError, TagEntityGQLModel](rule=only_admin),
            TagRbacProviderExtension[DeleteError, TagEntityGQLModel](),
            LoadDataExtension[DeleteError, TagEntityGQLModel](),
        ],
    )
    async def tag_entity_unassign_by_admin(self, info: ApplicationInfo, tag_entity: TagEntityDeleteGQLModel, db_row: typing.Any, rbacobject_id: IDType) -> typing.Optional[DeleteError[TagEntityGQLModel]]:
        service = info.ServiceCtx.Services.TagEntityService
        return await service.ExecuteServiceMethod(
            service.Delete(ctx=info.ServiceCtx, entity=tag_entity),
            Error=service.CreateErrorCallback(ErrorClass=DeleteError[TagEntityGQLModel], code='6a1f58b9-3e0c-47d2-95c8-c2b7e4910d3f', location='tag_entity_unassign_by_admin', _input=tag_entity, _entity=TagEntityGQLModel.from_dataclass(db_row)),
            OK=lambda result: None,
        )

    @strawberry.mutation(
        description='Replace the tag of a colleague\'s assignment; allowed for members of the group the current tag belongs to, the new tag must be from the same group or the university',
        permission_classes=[OnlyForAuthentized],
        extensions=[
            UsableTagExtension[UpdateError, TagEntityGQLModel](),
            TagAccessExtension[UpdateError, TagEntityGQLModel](rule=TagAccess.can_edit),
            TagEntityRbacProviderExtension[UpdateError, TagEntityGQLModel](),
            LoadDataExtension[UpdateError, TagEntityGQLModel](),
        ],
    )
    async def tag_entity_update_by_group(self, info: ApplicationInfo, tag_entity: TagEntityUpdateGQLModel, db_row: typing.Any, rbacobject_id: IDType) -> typing.Union[TagEntityGQLModel, UpdateError[TagEntityGQLModel]]:
        service = info.ServiceCtx.Services.TagEntityService
        return await service.ExecuteServiceMethod(
            service.ReplaceTagInGroup(ctx=info.ServiceCtx, entity=tag_entity),
            Error=service.CreateErrorCallback(ErrorClass=UpdateError[TagEntityGQLModel], code='d2f61b8c-07a5-4e39-b4c1-8a9e53f70d16', location='tag_entity_update_by_group', _input=tag_entity, _entity=TagEntityGQLModel.from_dataclass(db_row)),
            OK=TagEntityGQLModel.from_dataclass,
        )

    @strawberry.mutation(
        description='Remove a colleague\'s assignment; allowed for members of the group its tag belongs to',
        permission_classes=[OnlyForAuthentized],
        extensions=[
            TagAccessExtension[DeleteError, TagEntityGQLModel](rule=TagAccess.can_edit),
            TagEntityRbacProviderExtension[DeleteError, TagEntityGQLModel](),
            LoadDataExtension[DeleteError, TagEntityGQLModel](),
        ],
    )
    async def tag_entity_unassign_by_group(self, info: ApplicationInfo, tag_entity: TagEntityDeleteGQLModel, db_row: typing.Any, rbacobject_id: IDType) -> typing.Optional[DeleteError[TagEntityGQLModel]]:
        service = info.ServiceCtx.Services.TagEntityService
        return await service.ExecuteServiceMethod(
            service.Delete(ctx=info.ServiceCtx, entity=tag_entity),
            Error=service.CreateErrorCallback(ErrorClass=DeleteError[TagEntityGQLModel], code='58c3a07e-f1d9-4b26-87e4-3b60d2c9a5f1', location='tag_entity_unassign_by_group', _input=tag_entity, _entity=TagEntityGQLModel.from_dataclass(db_row)),
            OK=lambda result: None,
        )
