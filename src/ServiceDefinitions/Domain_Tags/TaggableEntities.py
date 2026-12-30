"""Druhy entit, které jde označit tagem, a ověření, že je přihlášený uživatel vidí.

Entity patří jiným subgrafům, známe jen jejich ID. Před přiřazením se proto jménem uživatele zeptáme
služby, které entita patří. Další druh entity se přidá jedním řádkem v TAGGABLE_ENTITIES.
"""

import dataclasses
import logging
import os
import uuid

import aiohttp

from src.ServiceDefinitions.BaseService import ServiceExceptionWithCode
from src.ServiceDefinitions.Domain_Tags import ErrorCodes
from src.ServiceDefinitions.ServiceContext import ServiceContext

logger = logging.getLogger(__name__)

TIMEOUT = aiohttp.ClientTimeout(total=5)


@dataclasses.dataclass(frozen=True)
class TaggableEntity:
    name: str
    type_id: uuid.UUID      # hodnota entity_type_id v přiřazení
    query_field: str        # dotaz <entita>ById ve službě, které entita patří
    url_variable: str       # proměnná prostředí s adresou služby
    default_url: str

    @property
    def url(self) -> str:
        return os.environ.get(self.url_variable) or self.default_url


_PROJECTS = ('GQL_PROJECTS_ENDPOINT_URL', 'http://gql_projects:8000/gql')
_OFFICE = ('GQL_OFFICE_ENDPOINT_URL', 'http://gql_office:8000/gql')
_GRANTING = ('GQL_GRANTING_ENDPOINT_URL', 'http://gql_granting:8000/gql')

TAGGABLE_ENTITIES = {
    entity.type_id: entity
    for entity in (
        TaggableEntity('projekt', uuid.UUID('f78e9144-32c5-48b5-9b34-a36266949e4d'), 'projectById', *_PROJECTS),
        TaggableEntity('událost', uuid.UUID('3b9f5c1e-7d24-4a86-b0e3-52c8a1f6d907'), 'eventById', *_OFFICE),
        TaggableEntity('předmět', uuid.UUID('c06e2d74-91ab-4f35-8c1d-e7b4093f5a62'), 'subjectById', *_GRANTING),
        TaggableEntity('studijní plán', uuid.UUID('8a41d7f3-2c5e-4b90-a6f8-1d39e05bc274'), 'studyPlanById', *_GRANTING),
    )
}


def _user_token(ctx: ServiceContext) -> str | None:
    """JWT přihlášeného uživatele; hledá se na stejných místech jako ve WhoAmIExtension."""
    if ctx.request is None:
        return None
    token = ctx.request.cookies.get('authorization')
    if token:
        return token
    scheme, _, token = (ctx.request.headers.get('Authorization') or '').partition(' ')
    return token if scheme == 'Bearer' and token else None


async def _load_entity(ctx: ServiceContext, entity: TaggableEntity, entity_id: uuid.UUID) -> dict | None:
    query = f'query TaggedEntity($id: UUID!) {{ entity: {entity.query_field}(id: $id) {{ id created lastchange }} }}'
    token = _user_token(ctx)
    async with aiohttp.ClientSession(cookies={'authorization': token} if token else None, timeout=TIMEOUT) as session:
        async with session.post(entity.url, json={'query': query, 'variables': {'id': str(entity_id)}}) as response:
            response.raise_for_status()
            data = (await response.json())['data']
            return data['entity'] if data else None


async def ensure_taggable(ctx: ServiceContext, entity_type_id: uuid.UUID, entity_id: uuid.UUID) -> None:
    """Skončí chybou, pokud druh entity neznáme, uživatel entitu nevidí nebo to nejde ověřit."""
    location = 'TaggableEntities.ensure_taggable'
    entity = TAGGABLE_ENTITIES.get(entity_type_id)
    if entity is None:
        raise ServiceExceptionWithCode('Entities of this type cannot be tagged', code=ErrorCodes.TAG_ENTITY_TYPE_NOT_SUPPORTED, location=location)
    try:
        row = await _load_entity(ctx, entity, entity_id)
    except Exception as e:
        logger.exception('Tagged entity check failed (%s)', entity.query_field)
        raise ServiceExceptionWithCode('The tagged entity could not be verified', code=ErrorCodes.TAG_ENTITY_TARGET_UNVERIFIED, location=location) from e
    # Subgrafy vrací pro neexistující záznam „skořápku“ s vyplněným id, proto id samo nic nedokazuje.
    if row is None or not (row['created'] or row['lastchange']):
        raise ServiceExceptionWithCode('The tagged entity was not found', code=ErrorCodes.TAG_ENTITY_TARGET_NOT_FOUND, location=location)
