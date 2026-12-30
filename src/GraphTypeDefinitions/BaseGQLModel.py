import datetime
import typing
import uuid

import strawberry
from strawberry.federation.schema_directive import Location, schema_directive
from strawberry.directive import DirectiveLocation
from src.GraphTypeDefinitions.OnlyForAuthentized import OnlyForAuthentized
from uoishelpers.resolvers import getLoadersFromInfo

from src.GraphTypeDefinitions.ApplicationInfo import ApplicationInfo
from src.common.protocols import EntityProtocol

IDType = uuid.UUID


@schema_directive(
    repeatable=True,
    compose=True,
    description='Description for foreign keys',
    locations=[Location.INPUT_FIELD_DEFINITION, Location.FIELD_DEFINITION, DirectiveLocation.FIELD],
)
class Relation:
    to: str
    field: str = 'id'


@strawberry.federation.interface(description='Entity representing an interface')
class BaseGQLModel:
    LoaderName: typing.ClassVar[str | None] = None
    _dbdata: strawberry.Private[EntityProtocol | None] = None

    id: IDType = strawberry.field(description='primary key', permission_classes=[OnlyForAuthentized])
    lastchange: typing.Optional[datetime.datetime] = strawberry.field(default=None, description='timestamp', permission_classes=[OnlyForAuthentized])
    created: typing.Optional[datetime.datetime] = strawberry.field(default=None, description='date & time of entity creation', permission_classes=[OnlyForAuthentized])
    createdby_id: typing.Optional[IDType] = strawberry.field(default=None, description='who created this entity', permission_classes=[OnlyForAuthentized])
    changedby_id: typing.Optional[IDType] = strawberry.field(default=None, description='who changed this entity', permission_classes=[OnlyForAuthentized])
    rbacobject_id: typing.Optional[IDType] = strawberry.field(default=None, description='rbac ruling object', permission_classes=[OnlyForAuthentized])

    # Interface BaseGQLModel ostatnich subgrafu (ug, office, granting, projects) obsahuje
    # i tyto vazby. Apollo interface slucuje, takze kazdy nas typ je musi implementovat,
    # jinak kompozice supergrafu selze (INTERFACE_FIELD_NO_IMPLEM). Vraci se jen reference
    # {id}; zbytek entity doplni vlastnicky subgraf (UG) pres gateway.
    @strawberry.field(description='who created this entity', permission_classes=[OnlyForAuthentized])
    def createdby(self) -> typing.Optional[typing.Annotated['UserGQLModel', strawberry.lazy('src.GraphTypeDefinitions.Domain_UG.UserGQLModel')]]:
        from src.GraphTypeDefinitions.Domain_UG.UserGQLModel import UserGQLModel
        return None if self.createdby_id is None else UserGQLModel(id=self.createdby_id)

    @strawberry.field(description='who changed this entity', permission_classes=[OnlyForAuthentized])
    def changedby(self) -> typing.Optional[typing.Annotated['UserGQLModel', strawberry.lazy('src.GraphTypeDefinitions.Domain_UG.UserGQLModel')]]:
        from src.GraphTypeDefinitions.Domain_UG.UserGQLModel import UserGQLModel
        return None if self.changedby_id is None else UserGQLModel(id=self.changedby_id)

    @strawberry.field(description='rbac ruling object', permission_classes=[OnlyForAuthentized])
    def rbacobject(self) -> typing.Optional[typing.Annotated['RBACObjectGQLModel', strawberry.lazy('src.GraphTypeDefinitions.Domain_UG.RBACObjectGQLModel')]]:
        from src.GraphTypeDefinitions.Domain_UG.RBACObjectGQLModel import RBACObjectGQLModel
        return None if self.rbacobject_id is None else RBACObjectGQLModel(id=self.rbacobject_id)

    @classmethod
    def getLoader(cls, info: ApplicationInfo) -> typing.Any:
        if cls.LoaderName is None:
            raise NotImplementedError(f'{cls.__name__}.LoaderName is not defined')
        loaders = getLoadersFromInfo(info)
        loaders = info.loaders
        return getattr(loaders, cls.LoaderName)

    @classmethod
    def from_dataclass(cls, db_row):
        return cls.from_db(db_row)

    @classmethod
    def from_db(cls, db_row):
        if db_row is None:
            return None
        result = cls(id=db_row.id, _dbdata=db_row)
        # Resolvery typu ScalarResolver čtou FK přes getattr(self, '<fk>_id'), proto se
        # deklarovaná skalární pole naplní z již načtených hodnot řádku. Čte se jen
        # vars(db_row), aby se u ORM instance nespustil lazy-load v async kontextu.
        loaded = getattr(db_row, '__dict__', {})
        definition = getattr(cls, '__strawberry_definition__', None)
        for field in getattr(definition, 'fields', []):
            name = field.python_name
            if field.base_resolver is None and name != 'id' and name in loaded:
                setattr(result, name, loaded[name])
        return result

    @classmethod
    async def load_with_loader(cls, info: ApplicationInfo, id: IDType):
        _id = IDType(id) if isinstance(id, str) else id
        if _id is None:
            return None
        db_row = await cls.getLoader(info).load(_id)
        return cls.from_db(db_row) if db_row is not None else cls(id=_id)

    @classmethod
    async def load_by_id(cls, info: ApplicationInfo, id: IDType):
        """Resolver dotazu <entity>_by_id: neexistujici (napr. smazany) zaznam vraci null.

        load_with_loader pri nenalezeni vraci "skorapku" s pouhym id, coz je zadouci pro
        federaci (resolve_reference), ale ne pro primy dotaz z API.
        """
        _id = IDType(id) if isinstance(id, str) else id
        if _id is None:
            return None
        db_row = await cls.getLoader(info).load(_id)
        return cls.from_db(db_row) if db_row is not None else None

    @classmethod
    async def resolve_reference(cls, info: ApplicationInfo, id: IDType, **otherData):
        loaded = await cls.load_with_loader(info=info, id=id)
        if loaded is None:
            return None
        for key, value in otherData.items():
            setattr(loaded, key, value)
        return loaded

    def get_db_value(self, field_name: str, default=None):
        explicit_value = getattr(self, field_name, None)
        if explicit_value is not None:
            return explicit_value
        if self._dbdata is not None and hasattr(self._dbdata, field_name):
            return getattr(self._dbdata, field_name)
        return default
