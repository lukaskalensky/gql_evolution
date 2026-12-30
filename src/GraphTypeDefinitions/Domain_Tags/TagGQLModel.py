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
    VectorResolver,
    createInputs2,
)

from src.GraphTypeDefinitions.ApplicationInfo import ApplicationInfo
from src.GraphTypeDefinitions.BaseGQLModel import BaseGQLModel, IDType
from src.GraphTypeDefinitions.OnlyForAuthentized import OnlyForAuthentized
from src.ServiceDefinitions.Domain_Tags.TagAccess import TagAccess, VisibleTagLoader

from .permissions import TagAccessExtension, TagGroupRbacProviderExtension, TagRbacProviderExtension, get_tag_access, only_admin

TagTypeGQLModel = typing.Annotated['TagTypeGQLModel', strawberry.lazy('.TagTypeGQLModel')]
TagEntityGQLModel = typing.Annotated['TagEntityGQLModel', strawberry.lazy('.TagEntityGQLModel')]
TagEntityInputFilter = typing.Annotated['TagEntityInputFilter', strawberry.lazy('.TagEntityGQLModel')]


@createInputs2
class TagInputFilter:
    id: IDType
    name: str
    label: str
    color: str
    description: str
    type_id: IDType


@strawberry.federation.type(keys=['id'], description='Tag definition which can be assigned to entities')
class TagGQLModel(BaseGQLModel):
    LoaderName = 'TagModel'

    @classmethod
    def getLoader(cls, info: ApplicationInfo) -> VisibleTagLoader:
        """Všechna čtení přes GraphQL vrací jen záznamy, které uživatel smí vidět."""
        return VisibleTagLoader(info.loaders, lambda: get_tag_access(info))

    @classmethod
    async def resolve_reference(cls, info: ApplicationInfo, id: IDType, **otherData):
        """Skrytý záznam vrací null, stejně jako neexistující."""
        return await cls.load_by_id(info=info, id=id)

    name: typing.Optional[str] = strawberry.field(default=None, description='Internal tag name', permission_classes=[OnlyForAuthentized])
    label: typing.Optional[str] = strawberry.field(default=None, description='Displayed tag label', permission_classes=[OnlyForAuthentized])
    color: typing.Optional[str] = strawberry.field(default=None, description='Tag color', permission_classes=[OnlyForAuthentized])
    description: typing.Optional[str] = strawberry.field(default=None, description='Meaning of the tag', permission_classes=[OnlyForAuthentized])
    type_id: typing.Optional[IDType] = strawberry.field(default=None, description='Tag type id', permission_classes=[OnlyForAuthentized])

    type: typing.Optional[TagTypeGQLModel] = strawberry.field(description='Tag type', permission_classes=[OnlyForAuthentized], resolver=ScalarResolver[TagTypeGQLModel](fkey_field_name='type_id'))
    tag_entities: typing.List[TagEntityGQLModel] = strawberry.field(description='Assignments of this tag to entities', permission_classes=[OnlyForAuthentized], resolver=VectorResolver[TagEntityGQLModel](fkey_field_name='tag_id', whereType=TagEntityInputFilter))


@strawberry.interface(description='Tag queries')
class TagQuery:
    tag_by_id: typing.Optional[TagGQLModel] = strawberry.field(description='Get a tag by id', permission_classes=[OnlyForAuthentized], resolver=TagGQLModel.load_by_id)
    tag_page: typing.List[TagGQLModel] = strawberry.field(description='Get a page of tags', permission_classes=[OnlyForAuthentized], resolver=PageResolver[TagGQLModel](whereType=TagInputFilter))


@strawberry.input(description='Input type for creating a Tag')
class TagInsertGQLModel(InputModelMixin):
    getLoader = TagGQLModel.getLoader

    id: typing.Optional[IDType] = strawberry.field(description='Client generated id', default=None)
    name: typing.Optional[str] = strawberry.field(description='Internal tag name', default=None)
    label: typing.Optional[str] = strawberry.field(description='Displayed tag label', default=None)
    color: typing.Optional[str] = strawberry.field(description='Tag color', default=None)
    description: typing.Optional[str] = strawberry.field(description='Meaning of the tag', default=None)
    type_id: typing.Optional[IDType] = strawberry.field(description='Tag type id', default=None)
    rbacobject_id: typing.Optional[IDType] = strawberry.field(description='Existing group the tag belongs to, the user must be its member; or the id of the user for a personal tag, which only the user and the administrator can see (default is the university, which requires the administrator role)', default=None)
    createdby_id: strawberry.Private[IDType] = None


@strawberry.input(description='Input type for updating a Tag')
class TagUpdateGQLModel:
    id: IDType = strawberry.field(description='Tag id')
    lastchange: datetime.datetime = strawberry.field(description='Timestamp')
    name: typing.Optional[str] = strawberry.field(description='Internal tag name', default=strawberry.UNSET)
    label: typing.Optional[str] = strawberry.field(description='Displayed tag label', default=strawberry.UNSET)
    color: typing.Optional[str] = strawberry.field(description='Tag color', default=strawberry.UNSET)
    description: typing.Optional[str] = strawberry.field(description='Meaning of the tag', default=strawberry.UNSET)
    type_id: typing.Optional[IDType] = strawberry.field(description='Tag type id', default=strawberry.UNSET)
    changedby_id: strawberry.Private[IDType] = None


@strawberry.input(description='Input type for updating a Tag by the administrator')
class TagUpdateByAdminGQLModel(TagUpdateGQLModel):
    rbacobject_id: typing.Optional[IDType] = strawberry.field(description='Group the tag is moved to (null means the university)', default=strawberry.UNSET)


@strawberry.input(description='Input type for deleting a Tag')
class TagDeleteGQLModel:
    id: IDType = strawberry.field(description='Tag id')
    lastchange: datetime.datetime = strawberry.field(description='Last change')


@strawberry.input(description='Input type for cleaning up after a user who left')
class TagUserCleanupInputGQLModel:
    id: IDType = strawberry.field(description='User id')


@strawberry.type(description='Result of cleaning up after a user who left')
class TagUserCleanupGQLModel:
    user_id: IDType = strawberry.field(description='User id')
    deleted_tags: int = strawberry.field(description='Number of deleted personal tags')
    deleted_assignments: int = strawberry.field(description='Number of deleted tag assignments')


@strawberry.interface(description='Tag mutations')
class TagMutation:
    @strawberry.mutation(
        description='Insert a personal Tag or a Tag of an existing group; allowed for its members, university tags require the administrator role',
        permission_classes=[OnlyForAuthentized],
        extensions=[
            TagAccessExtension[InsertError, TagGQLModel](rule=TagAccess.can_edit),
            TagGroupRbacProviderExtension[InsertError, TagGQLModel](),
        ],
    )
    async def tag_insert(self, info: ApplicationInfo, tag: TagInsertGQLModel, rbacobject_id: IDType) -> typing.Union[TagGQLModel, InsertError[TagGQLModel]]:
        tag.rbacobject_id = rbacobject_id
        service = info.ServiceCtx.Services.TagService
        return await service.ExecuteServiceMethod(
            service.Create(ctx=info.ServiceCtx, entity=tag),
            Error=service.CreateErrorCallback(ErrorClass=InsertError[TagGQLModel], code='d7abe3a6-d42c-4dc3-91b2-7095813c03a6', location='tag_insert', _input=tag),
            OK=TagGQLModel.from_dataclass,
        )

    @strawberry.mutation(
        description='Update a Tag; allowed for members of its group, university tags require the administrator role',
        permission_classes=[OnlyForAuthentized],
        extensions=[
            TagAccessExtension[UpdateError, TagGQLModel](rule=TagAccess.can_edit),
            TagGroupRbacProviderExtension[UpdateError, TagGQLModel](),
            LoadDataExtension[UpdateError, TagGQLModel](),
        ],
    )
    async def tag_update(self, info: ApplicationInfo, tag: TagUpdateGQLModel, db_row: typing.Any, rbacobject_id: IDType) -> typing.Union[TagGQLModel, UpdateError[TagGQLModel]]:
        service = info.ServiceCtx.Services.TagService
        return await service.ExecuteServiceMethod(
            service.Update(ctx=info.ServiceCtx, entity=tag),
            Error=service.CreateErrorCallback(ErrorClass=UpdateError[TagGQLModel], code='debbb893-56df-4ae4-8077-227cfa4efdd8', location='tag_update', _input=tag, _entity=TagGQLModel.from_dataclass(db_row)),
            OK=TagGQLModel.from_dataclass,
        )

    @strawberry.mutation(
        description='Update a personal Tag; allowed only for its owner',
        permission_classes=[OnlyForAuthentized],
        extensions=[LoadDataExtension[UpdateError, TagGQLModel]()],
    )
    async def tag_update_by_owner(self, info: ApplicationInfo, tag: TagUpdateGQLModel, db_row: typing.Any) -> typing.Union[TagGQLModel, UpdateError[TagGQLModel]]:
        service = info.ServiceCtx.Services.TagService
        return await service.ExecuteServiceMethod(
            service.UpdateByOwner(ctx=info.ServiceCtx, entity=tag),
            Error=service.CreateErrorCallback(ErrorClass=UpdateError[TagGQLModel], code='2b7c90e4-d615-4f38-a0c9-e84f13b56d7a', location='tag_update_by_owner', _input=tag, _entity=TagGQLModel.from_dataclass(db_row)),
            OK=TagGQLModel.from_dataclass,
        )

    @strawberry.mutation(
        description='Update any Tag including its group; requires the administrator role on the university',
        permission_classes=[OnlyForAuthentized],
        extensions=[
            TagAccessExtension[UpdateError, TagGQLModel](rule=only_admin),
            TagRbacProviderExtension[UpdateError, TagGQLModel](),
            LoadDataExtension[UpdateError, TagGQLModel](),
        ],
    )
    async def tag_update_by_admin(self, info: ApplicationInfo, tag: TagUpdateByAdminGQLModel, db_row: typing.Any, rbacobject_id: IDType) -> typing.Union[TagGQLModel, UpdateError[TagGQLModel]]:
        if tag.rbacobject_id is None:
            tag.rbacobject_id = rbacobject_id
        service = info.ServiceCtx.Services.TagService
        return await service.ExecuteServiceMethod(
            service.Update(ctx=info.ServiceCtx, entity=tag),
            Error=service.CreateErrorCallback(ErrorClass=UpdateError[TagGQLModel], code='91d4e6f8-35ab-4c70-96be-0f2a7c8d51e3', location='tag_update_by_admin', _input=tag, _entity=TagGQLModel.from_dataclass(db_row)),
            OK=TagGQLModel.from_dataclass,
        )

    @strawberry.mutation(
        description='Delete a Tag; members of its group can delete it when it is not assigned, the administrator and the owner of a personal tag delete it including its assignments',
        permission_classes=[OnlyForAuthentized],
        extensions=[
            TagAccessExtension[DeleteError, TagGQLModel](rule=TagAccess.can_edit),
            TagGroupRbacProviderExtension[DeleteError, TagGQLModel](),
            LoadDataExtension[DeleteError, TagGQLModel](),
        ],
    )
    async def tag_delete(self, info: ApplicationInfo, tag: TagDeleteGQLModel, db_row: typing.Any, rbacobject_id: IDType) -> typing.Optional[DeleteError[TagGQLModel]]:
        service = info.ServiceCtx.Services.TagService
        access = await get_tag_access(info)
        delete = service.DeleteWithAssignments if access.is_admin or access.owns(rbacobject_id) else service.Delete
        return await service.ExecuteServiceMethod(
            delete(ctx=info.ServiceCtx, entity=tag),
            Error=service.CreateErrorCallback(ErrorClass=DeleteError[TagGQLModel], code='c1ebd344-fa9f-4f3c-afd8-cf17d0bbfbee', location='tag_delete', _input=tag, _entity=TagGQLModel.from_dataclass(db_row)),
            OK=lambda result: None,
        )

    @strawberry.mutation(
        description='Clean up after a user who left: delete their personal tags including assignments and their assignments of university tags; requires the administrator role on the university',
        permission_classes=[OnlyForAuthentized],
        extensions=[
            TagAccessExtension[DeleteError, TagGQLModel](rule=only_admin),
            TagRbacProviderExtension[DeleteError, TagGQLModel](),
        ],
    )
    async def tag_user_cleanup(self, info: ApplicationInfo, user: TagUserCleanupInputGQLModel, rbacobject_id: IDType) -> typing.Union[TagUserCleanupGQLModel, DeleteError[TagGQLModel]]:
        service = info.ServiceCtx.Services.TagService
        return await service.ExecuteServiceMethod(
            service.CleanupUser(ctx=info.ServiceCtx, user_id=user.id),
            Error=service.CreateErrorCallback(ErrorClass=DeleteError[TagGQLModel], code='f3a16d84-5c2b-4e07-9b90-28d7c4e1605a', location='tag_user_cleanup', _input=user),
            OK=lambda result: TagUserCleanupGQLModel(user_id=result.user_id, deleted_tags=result.deleted_tags, deleted_assignments=result.deleted_assignments),
        )
