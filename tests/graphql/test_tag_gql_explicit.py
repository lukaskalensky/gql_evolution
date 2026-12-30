"""
Explicitní GraphQL testy domény Tags (TagType, Tag, TagEntity).

Běží nad skutečným schématem se SessionCommitExtension a lokálními fake
WhoAmI/permission extensions, stejně jako testy Event domény.
"""

from __future__ import annotations

import copy
import uuid

import pytest

from src.GraphTypeDefinitions.Domain_Tags.permissions import TAG_ADMIN_ROLETYPE_ID, TAG_RBACOBJECT_ID, is_tag_admin
from src.ServiceDefinitions.Domain_Tags import ErrorCodes, TaggableEntities
from tests.support.asserts import assert_delete, assert_insert, assert_read, assert_typename_with_error, assert_update


def make_user(role_name: str | None, roletype_id: uuid.UUID | None = None) -> dict:
    roles = [] if role_name is None else [{"name": role_name, "roletype": {"id": str(roletype_id or uuid.uuid4()), "name": role_name}, "valid": True}]
    return {"id": str(uuid.uuid4()), "name": "pytest tag user", "email": "pytest@example.test", "roles": roles}


ADMIN = make_user("administrátor", TAG_ADMIN_ROLETYPE_ID)
REAL_ENSURE_TAGGABLE = TaggableEntities.ensure_taggable


@pytest.fixture(autouse=True)
def entity_is_visible(monkeypatch):
    """Ověření entity v cizí službě má vlastní testy (test_taggable_entities.py)."""

    async def ensure_taggable(ctx, entity_type_id, entity_id):
        return None

    monkeypatch.setattr(TaggableEntities, "ensure_taggable", ensure_taggable)


@pytest.fixture
def SchemaExecutor(SchemaExecutor, explicit_gql_context):
    """Kontext je v testu sdílený mezi operacemi; v produkci má každý request nový, tedy bez starých chyb."""

    async def execute(*args, **kwargs):
        explicit_gql_context["errors"] = []
        return await SchemaExecutor(*args, **kwargs)

    return execute


@pytest.fixture
def AsUser(WhoAmIExtensionOverride, RolePermissionSchemaExtensionOverride, explicit_gql_context):
    """Přepne uživatele, za kterého se provádějí další GraphQL operace.

    Role uživatele se zároveň vrací jako jeho role na RBAC objektu (skupina Univerzita),
    vůči kterému se autorizují mutace typů tagů a tagů.
    """

    async def ug_client(query, variables):
        return {"data": {"me": {"memberships": []}}}

    explicit_gql_context["ug_client"] = ug_client

    def as_user(user: dict) -> None:
        WhoAmIExtensionOverride.set_user(user)
        RolePermissionSchemaExtensionOverride.set_response({"result": user["roles"]})

    yield as_user
    WhoAmIExtensionOverride.reset()
    RolePermissionSchemaExtensionOverride.reset()


TAG_TYPE_INSERT = """
mutation TagTypeInsert($tagType: TagTypeInsertGQLModel!) {
  tagTypeInsert(tagType: $tagType) {
    __typename
    ... on TagTypeGQLModel { id name nameEn parentId lastchange parent { id name } }
    ... on TagTypeGQLModelInsertError { msg code location }
  }
}
"""

TAG_TYPE_UPDATE = """
mutation TagTypeUpdate($tagType: TagTypeUpdateGQLModel!) {
  tagTypeUpdate(tagType: $tagType) {
    __typename
    ... on TagTypeGQLModel { id name nameEn parentId lastchange }
    ... on TagTypeGQLModelUpdateError { msg code location Entity { id name } }
  }
}
"""

TAG_TYPE_DELETE = """
mutation TagTypeDelete($tagType: TagTypeDeleteGQLModel!) {
  tagTypeDelete(tagType: $tagType) {
    __typename
    ... on TagTypeGQLModelDeleteError { msg code location }
  }
}
"""

TAG_INSERT = """
mutation TagInsert($tag: TagInsertGQLModel!) {
  tagInsert(tag: $tag) {
    __typename
    ... on TagGQLModel { id name label color description typeId lastchange type { id name } }
    ... on TagGQLModelInsertError { msg code location }
  }
}
"""

TAG_UPDATE = """
mutation TagUpdate($tag: TagUpdateGQLModel!) {
  tagUpdate(tag: $tag) {
    __typename
    ... on TagGQLModel { id name label color description lastchange }
    ... on TagGQLModelUpdateError { msg code location }
  }
}
"""

TAG_DELETE = """
mutation TagDelete($tag: TagDeleteGQLModel!) {
  tagDelete(tag: $tag) {
    __typename
    ... on TagGQLModelDeleteError { msg code location }
  }
}
"""

TAG_ENTITY_ASSIGN = """
mutation TagEntityAssign($tagEntity: TagEntityInsertGQLModel!) {
  tagEntityAssign(tagEntity: $tagEntity) {
    __typename
    ... on TagEntityGQLModel { id entityId entityTypeId tagId ownerId lastchange tag { id label } }
    ... on TagEntityGQLModelInsertError { msg code location }
  }
}
"""

TAG_ENTITY_UNASSIGN = """
mutation TagEntityUnassign($tagEntity: TagEntityDeleteGQLModel!) {
  tagEntityUnassign(tagEntity: $tagEntity) {
    __typename
    ... on TagEntityGQLModelDeleteError { msg code location }
  }
}
"""


async def insert_tag_type(execute, **values):
    return assert_insert(await execute(TAG_TYPE_INSERT, {"tagType": {"id": str(uuid.uuid4()), **values}}))


async def insert_tag(execute, **values):
    return assert_insert(await execute(TAG_INSERT, {"tag": {"id": str(uuid.uuid4()), **values}}))


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_tag_type_crud_and_tree_explicit(SchemaExecutor, AsUser):
    AsUser(ADMIN)
    root = await insert_tag_type(SchemaExecutor, name="pytest root", nameEn="pytest root en")
    child = await insert_tag_type(SchemaExecutor, name="pytest child", parentId=root["id"])
    assert child["parentId"] == root["id"]
    assert child["parent"] == {"id": root["id"], "name": "pytest root"}

    by_id = await SchemaExecutor(
        """
        query TagTypeById($id: UUID!) {
          tagTypeById(id: $id) { __typename id name lastchange children { id name } }
        }
        """,
        {"id": root["id"]},
    )
    assert [c["id"] for c in assert_read(by_id)["children"]] == [child["id"]]

    page = await SchemaExecutor(
        """
        query TagTypePage($where: TagTypeInputFilter) {
          tagTypePage(limit: 100, where: $where) { id name }
        }
        """,
        {"where": {"parent_id": {"_eq": root["id"]}}},
    )
    assert page.get("errors") is None
    assert [row["id"] for row in page["data"]["tagTypePage"]] == [child["id"]]

    # Kořen nelze smazat, dokud má podřízené typy.
    blocked = await SchemaExecutor(TAG_TYPE_DELETE, {"tagType": {"id": root["id"], "lastchange": root["lastchange"]}})
    assert_typename_with_error(blocked, code=ErrorCodes.TAG_TYPE_HAS_CHILDREN)

    # Cyklus ve stromu je odmítnut.
    cycle = await SchemaExecutor(TAG_TYPE_UPDATE, {"tagType": {"id": root["id"], "lastchange": root["lastchange"], "parentId": child["id"]}})
    assert_typename_with_error(cycle, code=ErrorCodes.TAG_TYPE_CYCLE)

    # Update mění jen předané atributy (nameEn zůstává).
    updated = assert_update(await SchemaExecutor(TAG_TYPE_UPDATE, {"tagType": {"id": root["id"], "lastchange": root["lastchange"], "name": "pytest root updated"}}))
    assert updated["name"] == "pytest root updated"
    assert updated["nameEn"] == "pytest root en"

    # Zastaralý lastchange vede na konflikt.
    stale = await SchemaExecutor(TAG_TYPE_UPDATE, {"tagType": {"id": root["id"], "lastchange": root["lastchange"], "name": "stale"}})
    assert_typename_with_error(stale, code=ErrorCodes.TAG_TYPE_CONFLICT)

    assert_delete(await SchemaExecutor(TAG_TYPE_DELETE, {"tagType": {"id": child["id"], "lastchange": child["lastchange"]}}))
    assert_delete(await SchemaExecutor(TAG_TYPE_DELETE, {"tagType": {"id": root["id"], "lastchange": updated["lastchange"]}}))


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_tag_crud_explicit(SchemaExecutor, AsUser):
    AsUser(ADMIN)
    tag_type = await insert_tag_type(SchemaExecutor, name="pytest tag type")
    tag = await insert_tag(SchemaExecutor, name="pytest-important", label="Důležité", color="#ff0000", typeId=tag_type["id"])
    assert tag["type"] == {"id": tag_type["id"], "name": "pytest tag type"}

    by_id = assert_read(await SchemaExecutor(
        """
        query TagById($id: UUID!) {
          tagById(id: $id) { __typename id label color lastchange type { id } tagEntities { id } }
        }
        """,
        {"id": tag["id"]},
    ))
    assert by_id["label"] == "Důležité"
    assert by_id["type"]["id"] == tag_type["id"]
    assert by_id["tagEntities"] == []

    page = await SchemaExecutor(
        """
        query TagPage($where: TagInputFilter) { tagPage(limit: 100, where: $where) { id label } }
        """,
        {"where": {"type_id": {"_eq": tag_type["id"]}}},
    )
    assert page.get("errors") is None
    assert [row["id"] for row in page["data"]["tagPage"]] == [tag["id"]]

    missing_type = await SchemaExecutor(TAG_INSERT, {"tag": {"name": "pytest-bad", "typeId": str(uuid.uuid4())}})
    assert_typename_with_error(missing_type, code=ErrorCodes.TAG_TYPE_REFERENCE_NOT_FOUND)

    updated = assert_update(await SchemaExecutor(TAG_UPDATE, {"tag": {"id": tag["id"], "lastchange": tag["lastchange"], "label": "Velmi důležité"}}))
    assert updated["label"] == "Velmi důležité"
    assert updated["color"] == "#ff0000"

    assert_delete(await SchemaExecutor(TAG_DELETE, {"tag": {"id": tag["id"], "lastchange": updated["lastchange"]}}))
    assert_delete(await SchemaExecutor(TAG_TYPE_DELETE, {"tagType": {"id": tag_type["id"], "lastchange": tag_type["lastchange"]}}))


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_tag_insert_sets_university_rbacobject_explicit(SchemaExecutor, AsUser):
    """Typy tagů i tagy jsou sdílený číselník -> RBAC objektem je Univerzita, ne autor."""
    AsUser(ADMIN)
    tag_type = await insert_tag_type(SchemaExecutor, name="pytest rbac type")
    tag = await insert_tag(SchemaExecutor, name="pytest-rbac", typeId=tag_type["id"])

    query = """
    query Rbac($typeId: UUID!, $tagId: UUID!) {
      tagTypeById(id: $typeId) { id rbacobjectId createdbyId }
      tagById(id: $tagId) { id rbacobjectId createdbyId }
    }
    """
    result = await SchemaExecutor(query, {"typeId": tag_type["id"], "tagId": tag["id"]})
    assert result.get("errors") is None, result
    for row in (result["data"]["tagTypeById"], result["data"]["tagById"]):
        assert row["rbacobjectId"] == str(TAG_RBACOBJECT_ID)
        assert row["rbacobjectId"] != row["createdbyId"]

    assert_delete(await SchemaExecutor(TAG_DELETE, {"tag": {"id": tag["id"], "lastchange": tag["lastchange"]}}))
    assert_delete(await SchemaExecutor(TAG_TYPE_DELETE, {"tagType": {"id": tag_type["id"], "lastchange": tag_type["lastchange"]}}))


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_tag_type_author_stamps_and_by_id_after_delete_explicit(SchemaExecutor, AsUser):
    """createdbyId/changedbyId plni sluzba z prihlaseneho uzivatele; smazany zaznam je pres byId null."""
    author = make_user("administrátor", TAG_ADMIN_ROLETYPE_ID)
    editor = make_user("administrátor", TAG_ADMIN_ROLETYPE_ID)
    query = """
    query TagTypeAuthor($id: UUID!) {
      tagTypeById(id: $id) { __typename id lastchange createdbyId changedbyId createdby { id } changedby { id } }
    }
    """

    AsUser(author)
    tag_type = await insert_tag_type(SchemaExecutor, name="pytest author type")
    row = assert_read(await SchemaExecutor(query, {"id": tag_type["id"]}))
    assert row["createdbyId"] == author["id"]
    assert row["createdby"] == {"id": author["id"]}

    AsUser(editor)
    updated = assert_update(await SchemaExecutor(TAG_TYPE_UPDATE, {"tagType": {"id": tag_type["id"], "lastchange": row["lastchange"], "name": "pytest author type 2"}}))
    row = assert_read(await SchemaExecutor(query, {"id": tag_type["id"]}))
    assert row["createdbyId"] == author["id"]
    assert row["changedbyId"] == editor["id"]
    assert row["changedby"] == {"id": editor["id"]}

    assert_delete(await SchemaExecutor(TAG_TYPE_DELETE, {"tagType": {"id": tag_type["id"], "lastchange": updated["lastchange"]}}))
    after = await SchemaExecutor(query, {"id": tag_type["id"]})
    assert after.get("errors") is None, after
    assert after["data"]["tagTypeById"] is None

    missing = await SchemaExecutor(query, {"id": str(uuid.uuid4())})
    assert missing["data"]["tagTypeById"] is None


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_tag_mutations_require_admin_role_explicit(SchemaExecutor, AsUser):
    AsUser(make_user("student"))
    denied = await SchemaExecutor(TAG_INSERT, {"tag": {"name": "pytest-denied"}})
    error = assert_typename_with_error(denied)
    assert "not authorized" in error["msg"]

    denied_type = await SchemaExecutor(TAG_TYPE_INSERT, {"tagType": {"name": "pytest-denied"}})
    assert_typename_with_error(denied_type)


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_tag_mutations_authorize_against_university_explicit(SchemaExecutor, AsUser, RolePermissionSchemaExtensionOverride, explicit_gql_context, monkeypatch):
    """Role se ověřují vůči RBAC objektu Univerzita; globální role bez role na Univerzitě nestačí."""
    asked_rbac_ids = []
    original_load = RolePermissionSchemaExtensionOverride.load

    async def recording_load(self, key):
        asked_rbac_ids.append(str(key["id"]))
        return await original_load(self, key)

    monkeypatch.setattr(RolePermissionSchemaExtensionOverride, "load", recording_load)

    AsUser(ADMIN)
    tag_type = await insert_tag_type(SchemaExecutor, name="pytest rbac univerzita type")
    tag = await insert_tag(SchemaExecutor, name="pytest-rbac-univerzita", typeId=tag_type["id"])
    updated = assert_update(await SchemaExecutor(TAG_UPDATE, {"tag": {"id": tag["id"], "lastchange": tag["lastchange"], "label": "RBAC"}}))

    # Uživatel má globální roli administrátor, ale na Univerzitě žádnou roli nemá.
    RolePermissionSchemaExtensionOverride.set_response({"result": []})
    denied = await SchemaExecutor(TAG_DELETE, {"tag": {"id": tag["id"], "lastchange": updated["lastchange"]}})
    assert "not authorized" in assert_typename_with_error(denied)["msg"]

    RolePermissionSchemaExtensionOverride.set_response({"result": ADMIN["roles"]})
    assert_delete(await SchemaExecutor(TAG_DELETE, {"tag": {"id": tag["id"], "lastchange": updated["lastchange"]}}))
    assert_delete(await SchemaExecutor(TAG_TYPE_DELETE, {"tagType": {"id": tag_type["id"], "lastchange": tag_type["lastchange"]}}))

    assert len(asked_rbac_ids) == 6
    assert set(asked_rbac_ids) == {str(TAG_RBACOBJECT_ID)}


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_tag_entity_assign_and_unassign_explicit(SchemaExecutor, AsUser):
    """Scénář ze zadání: Project A -> Důležité, K projednání; odebrat smí jen vlastník."""
    owner = make_user(None)
    AsUser(ADMIN)
    important = await insert_tag(SchemaExecutor, name="pytest-important", label="Důležité")
    review = await insert_tag(SchemaExecutor, name="pytest-review", label="K projednání")

    project_a, project_type = str(uuid.uuid4()), str(uuid.uuid4())
    AsUser(owner)  # přiřazovat smí každý přihlášený uživatel, bez role
    first = assert_insert(await SchemaExecutor(TAG_ENTITY_ASSIGN, {"tagEntity": {"entityId": project_a, "entityTypeId": project_type, "tagId": important["id"]}}))
    second = assert_insert(await SchemaExecutor(TAG_ENTITY_ASSIGN, {"tagEntity": {"entityId": project_a, "entityTypeId": project_type, "tagId": review["id"]}}))
    assert first["ownerId"] == owner["id"]
    assert first["tag"] == {"id": important["id"], "label": "Důležité"}

    again = assert_insert(await SchemaExecutor(TAG_ENTITY_ASSIGN, {"tagEntity": {"entityId": project_a, "entityTypeId": project_type, "tagId": important["id"]}}))
    assert again["id"] == first["id"]

    page = await SchemaExecutor(
        """
        query TagsOfEntity($where: TagEntityInputFilter) {
          tagEntityPage(limit: 100, where: $where) { id tag { label } }
        }
        """,
        {"where": {"entity_id": {"_eq": project_a}}},
    )
    assert page.get("errors") is None
    assert sorted(row["tag"]["label"] for row in page["data"]["tagEntityPage"]) == ["Důležité", "K projednání"]

    missing_tag = await SchemaExecutor(TAG_ENTITY_ASSIGN, {"tagEntity": {"entityId": project_a, "entityTypeId": project_type, "tagId": str(uuid.uuid4())}})
    assert_typename_with_error(missing_tag, code=ErrorCodes.TAG_ENTITY_TAG_NOT_FOUND)

    by_id = assert_read(await SchemaExecutor(
        "query TagEntityById($id: UUID!) { tagEntityById(id: $id) { __typename id lastchange entityId owner { id } } }",
        {"id": first["id"]},
    ))
    assert by_id["owner"] == {"id": owner["id"]}

    # Cizí uživatel přiřazení odebrat nesmí.
    AsUser(make_user(None))
    not_owner = await SchemaExecutor(TAG_ENTITY_UNASSIGN, {"tagEntity": {"id": first["id"], "lastchange": first["lastchange"]}})
    assert_typename_with_error(not_owner, code=ErrorCodes.TAG_ENTITY_NOT_OWNER)

    AsUser(owner)
    for assignment in (first, second):
        assert_delete(await SchemaExecutor(TAG_ENTITY_UNASSIGN, {"tagEntity": {"id": assignment["id"], "lastchange": assignment["lastchange"]}}))

    AsUser(ADMIN)
    for tag in (important, review):
        assert_delete(await SchemaExecutor(TAG_DELETE, {"tag": {"id": tag["id"], "lastchange": tag["lastchange"]}}))


def tag_entity_update_mutation(name: str) -> str:
    return """
    mutation Update($tagEntity: TagEntityUpdateGQLModel!) {
      %s(tagEntity: $tagEntity) {
        __typename
        ... on TagEntityGQLModel { id entityId entityTypeId tagId ownerId changedbyId lastchange tag { id } }
        ... on TagEntityGQLModelUpdateError { msg code location Entity { id tagId } }
      }
    }
    """ % name


TAG_ENTITY_UPDATE = tag_entity_update_mutation("tagEntityUpdate")
TAG_ENTITY_UPDATE_BY_ADMIN = tag_entity_update_mutation("tagEntityUpdateByAdmin")
TAG_ENTITY_UPDATE_BY_GROUP = tag_entity_update_mutation("tagEntityUpdateByGroup")
TAG_ENTITY_UNASSIGN_BY_GROUP = TAG_ENTITY_UNASSIGN.replace("tagEntityUnassign(", "tagEntityUnassignByGroup(")
TAG_ENTITY_UNASSIGN_BY_ADMIN = TAG_ENTITY_UNASSIGN.replace("tagEntityUnassign(", "tagEntityUnassignByAdmin(")


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_tag_entity_update_by_owner_explicit(SchemaExecutor, AsUser):
    owner = make_user(None)
    AsUser(ADMIN)
    tags = [await insert_tag(SchemaExecutor, name=f"pytest-owner-update-{i}") for i in range(3)]
    target = {"entityId": str(uuid.uuid4()), "entityTypeId": str(uuid.uuid4())}

    AsUser(owner)
    first = assert_insert(await SchemaExecutor(TAG_ENTITY_ASSIGN, {"tagEntity": {**target, "tagId": tags[0]["id"]}}))
    second = assert_insert(await SchemaExecutor(TAG_ENTITY_ASSIGN, {"tagEntity": {**target, "tagId": tags[1]["id"]}}))

    def change(tag_id, lastchange=first["lastchange"]):
        return {"tagEntity": {"id": first["id"], "lastchange": lastchange, "tagId": tag_id}}

    duplicate = await SchemaExecutor(TAG_ENTITY_UPDATE, change(tags[1]["id"]))
    error = assert_typename_with_error(duplicate, code=ErrorCodes.TAG_ENTITY_DUPLICATE)
    assert error["Entity"] == {"id": first["id"], "tagId": tags[0]["id"]}

    # Cizí uživatel nesmí, a to ani správce: ten má vlastní mutaci.
    for stranger in (make_user(None), ADMIN):
        AsUser(stranger)
        denied = await SchemaExecutor(TAG_ENTITY_UPDATE, change(tags[2]["id"]))
        assert_typename_with_error(denied, code=ErrorCodes.TAG_ENTITY_NOT_OWNER)

    AsUser(owner)
    updated = assert_update(await SchemaExecutor(TAG_ENTITY_UPDATE, change(tags[2]["id"])))
    assert updated["tagId"] == updated["tag"]["id"] == tags[2]["id"]
    assert updated["ownerId"] == updated["changedbyId"] == owner["id"]
    assert {key: updated[key] for key in target} == target

    stale = await SchemaExecutor(TAG_ENTITY_UPDATE, change(tags[0]["id"]))
    assert_typename_with_error(stale, code=ErrorCodes.TAG_ENTITY_CONFLICT)

    # Entitu ani vlastníka nejde přes vstup vůbec poslat.
    for field in ("entityId", "entityTypeId", "ownerId"):
        variables = change(tags[0]["id"], updated["lastchange"])
        variables["tagEntity"][field] = str(uuid.uuid4())
        assert (await SchemaExecutor(TAG_ENTITY_UPDATE, variables)).get("errors")

    for row in (updated, second):
        assert_delete(await SchemaExecutor(TAG_ENTITY_UNASSIGN, {"tagEntity": {"id": row["id"], "lastchange": row["lastchange"]}}))
    AsUser(ADMIN)
    for tag in tags:
        assert_delete(await SchemaExecutor(TAG_DELETE, {"tag": {"id": tag["id"], "lastchange": tag["lastchange"]}}))


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_tag_entity_admin_update_and_unassign_explicit(SchemaExecutor, AsUser, RolePermissionSchemaExtensionOverride, explicit_gql_context, monkeypatch):
    """Správce uklidí přiřazení uživatele, který odešel; role se ověřuje vůči Univerzitě."""
    owner = make_user(None)
    AsUser(ADMIN)
    tags = [await insert_tag(SchemaExecutor, name=f"pytest-admin-update-{i}") for i in range(2)]
    AsUser(owner)
    row = assert_insert(await SchemaExecutor(TAG_ENTITY_ASSIGN, {"tagEntity": {"entityId": str(uuid.uuid4()), "entityTypeId": str(uuid.uuid4()), "tagId": tags[0]["id"]}}))
    update = {"tagEntity": {"id": row["id"], "lastchange": row["lastchange"], "tagId": tags[1]["id"]}}

    asked_rbac_ids = []
    original_load = RolePermissionSchemaExtensionOverride.load

    async def recording_load(self, key):
        asked_rbac_ids.append(str(key["id"]))
        return await original_load(self, key)

    monkeypatch.setattr(RolePermissionSchemaExtensionOverride, "load", recording_load)

    # Bez role správce neprojde ani vlastník, ani uživatel s globální rolí bez role na Univerzitě.
    for user in (owner, make_user("student"), ADMIN):
        AsUser(user)
        if user is ADMIN:
            RolePermissionSchemaExtensionOverride.set_response({"result": []})
        for mutation, variables in (
            (TAG_ENTITY_UPDATE_BY_ADMIN, update),
            (TAG_ENTITY_UNASSIGN_BY_ADMIN, {"tagEntity": {"id": row["id"], "lastchange": row["lastchange"]}}),
        ):
            denied = await SchemaExecutor(mutation, variables)
            assert "not authorized" in assert_typename_with_error(denied)["msg"]

    AsUser(ADMIN)
    updated = assert_update(await SchemaExecutor(TAG_ENTITY_UPDATE_BY_ADMIN, update))
    assert updated["tagId"] == tags[1]["id"]
    assert updated["ownerId"] == owner["id"]
    assert updated["changedbyId"] == ADMIN["id"]

    stale = await SchemaExecutor(TAG_ENTITY_UNASSIGN_BY_ADMIN, {"tagEntity": {"id": row["id"], "lastchange": row["lastchange"]}})
    assert_typename_with_error(stale, code=ErrorCodes.TAG_ENTITY_CONFLICT)
    assert_delete(await SchemaExecutor(TAG_ENTITY_UNASSIGN_BY_ADMIN, {"tagEntity": {"id": row["id"], "lastchange": updated["lastchange"]}}))
    assert set(asked_rbac_ids) == {str(TAG_RBACOBJECT_ID)}

    for tag in tags:
        assert_delete(await SchemaExecutor(TAG_DELETE, {"tag": {"id": tag["id"], "lastchange": tag["lastchange"]}}))


def tag_update_mutation(name: str, input_type: str) -> str:
    return """
    mutation Update($tag: %s!) {
      %s(tag: $tag) {
        __typename
        ... on TagGQLModel { id name label color description typeId rbacobjectId createdbyId changedbyId lastchange }
        ... on TagGQLModelUpdateError { msg code location }
      }
    }
    """ % (input_type, name)


TAG_GROUP_UPDATE = tag_update_mutation("tagUpdate", "TagUpdateGQLModel")
TAG_UPDATE_BY_OWNER = tag_update_mutation("tagUpdateByOwner", "TagUpdateGQLModel")
TAG_UPDATE_BY_ADMIN = tag_update_mutation("tagUpdateByAdmin", "TagUpdateByAdminGQLModel")


@pytest.fixture
def Groups(SchemaExecutor, AsUser, RolePermissionSchemaExtensionOverride, explicit_gql_context, monkeypatch):
    """Uživatelé s členstvím ve skupinách (odpovídá falešné UG) a volitelně správce Univerzity."""
    members: dict[str, set[str]] = {}
    admins: set[str] = set()
    current: dict[str, str] = {}

    async def load(self, key):
        allowed = str(key["id"]) == str(TAG_RBACOBJECT_ID) and str(key["user_id"]) in admins
        return {"result": ADMIN["roles"] if allowed else []}

    async def ug_client(query, variables):
        assert "memberships(where: {valid: {_eq: true}}" in query
        user_id = current["id"]
        return {"data": {"me": {"id": user_id, "memberships": [{"groupId": group} for group in members[user_id]]}}}

    monkeypatch.setattr(RolePermissionSchemaExtensionOverride, "load", load)
    explicit_gql_context["ug_client"] = ug_client

    def user_with(*groups, admin=False) -> dict:
        user = make_user(None)
        members[user["id"]] = {str(group) for group in groups}
        if admin:
            admins.add(user["id"])
        return user

    async def execute(user, operation, variables):
        AsUser(user)
        current["id"] = user["id"]
        return await SchemaExecutor(operation, variables)

    async def run(user, mutation, **tag):
        return await execute(user, mutation, {"tag": tag})

    user_with.run = run
    user_with.execute = execute
    user_with.members = members
    return user_with


async def visible_labels(Groups, user, tag_id) -> list[str]:
    result = await Groups.execute(user, "query Q($id: UUID!) { tagPage(where: {id: {_eq: $id}}) { label } }", {"id": tag_id})
    assert result.get("errors") is None, result
    return [row["label"] for row in result["data"]["tagPage"]]


async def visible_assignments(Groups, user, entity_id) -> list[str]:
    result = await Groups.execute(user, "query Q($id: UUID!) { tagEntityPage(limit: 100, where: {entity_id: {_eq: $id}}) { id } }", {"id": entity_id})
    assert result.get("errors") is None, result
    return [row["id"] for row in result["data"]["tagEntityPage"]]


def assert_not_found(result):
    assert "data not found" in assert_typename_with_error(result)["msg"]


def assert_not_authorized(result):
    assert "not authorized" in assert_typename_with_error(result)["msg"]


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_tag_belongs_to_selected_group_explicit(Groups):
    """Tag se zakládá do existující skupiny a mění ho jen její členové."""
    run = Groups.run
    group_a, group_b = str(uuid.uuid4()), str(uuid.uuid4())
    alice, colleague, bob = Groups(group_a), Groups(group_a), Groups(group_b)

    # Do cizí skupiny ani na Univerzitu (výchozí) člen skupiny A tag založit nesmí.
    assert_not_authorized(await run(alice, TAG_INSERT, name="pytest-foreign", rbacobjectId=group_b))
    assert_not_authorized(await run(alice, TAG_INSERT, name="pytest-default"))

    tag = assert_insert(await run(alice, TAG_INSERT, name="pytest-group", label="A", rbacobjectId=group_a))

    # Pro člena jiné skupiny tag vůbec neexistuje, kolega ze stejné skupiny ho změnit smí.
    assert_not_found(await run(bob, TAG_GROUP_UPDATE, id=tag["id"], lastchange=tag["lastchange"], name="x"))
    updated = assert_update(await run(colleague, TAG_GROUP_UPDATE, id=tag["id"], lastchange=tag["lastchange"], name="pytest-group-2"))
    assert updated["name"] == "pytest-group-2"
    assert updated["rbacobjectId"] == group_a
    assert updated["changedbyId"] == colleague["id"]

    # Skupinu přes tagUpdate změnit nejde, pole ve vstupu vůbec není.
    moved = await run(alice, TAG_GROUP_UPDATE, id=tag["id"], lastchange=updated["lastchange"], rbacobjectId=group_b)
    assert moved.get("errors")

    # Nepoužitý tag smaže kterýkoli člen skupiny.
    assert_not_found(await run(bob, TAG_DELETE, id=tag["id"], lastchange=updated["lastchange"]))
    assert_delete(await run(colleague, TAG_DELETE, id=tag["id"], lastchange=updated["lastchange"]))


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_personal_tag_belongs_only_to_its_owner_explicit(Groups):
    run, execute = Groups.run, Groups.execute
    group = str(uuid.uuid4())
    owner, colleague, university = Groups(group), Groups(group), Groups(admin=True)

    # Osobní tag jde založit jen sám sobě, ne jménem kolegy.
    assert_not_authorized(await run(colleague, TAG_INSERT, name="pytest-forged", rbacobjectId=owner["id"]))
    tag = assert_insert(await run(owner, TAG_INSERT, name="pytest-personal", label="Moje", rbacobjectId=owner["id"]))
    key = {"id": tag["id"], "lastchange": tag["lastchange"]}

    # Kolega ze stejné skupiny o něm neví ani ho nepoužije, správce ho vidí.
    target = {"entityId": str(uuid.uuid4()), "entityTypeId": str(uuid.uuid4()), "tagId": tag["id"]}
    assert await visible_labels(Groups, colleague, tag["id"]) == []
    assert await visible_labels(Groups, university, tag["id"]) == ["Moje"]
    for mutation in (TAG_GROUP_UPDATE, TAG_UPDATE_BY_OWNER):
        assert_not_found(await run(colleague, mutation, **key, label="x"))
    assert_not_found(await run(colleague, TAG_DELETE, **key))
    assert_typename_with_error(await execute(colleague, TAG_ENTITY_ASSIGN, {"tagEntity": target}), code=ErrorCodes.TAG_ENTITY_TAG_NOT_FOUND)

    # Vlastnická mutace je jen pro osobní tagy vlastníka, správce má vlastní.
    assert_typename_with_error(await run(university, TAG_UPDATE_BY_OWNER, **key, label="x"), code=ErrorCodes.TAG_NOT_OWNER)
    updated = assert_update(await run(owner, TAG_UPDATE_BY_OWNER, **key, name="pytest-personal-2", label="Nový"))
    assert (updated["name"], updated["label"], updated["rbacobjectId"]) == ("pytest-personal-2", "Nový", owner["id"])
    assert_typename_with_error(await run(owner, TAG_UPDATE_BY_OWNER, **key, label="stale"), code=ErrorCodes.TAG_CONFLICT)

    # Vlastník ho smaže i s přiřazeními; se zastaralým lastchange se nesmaže nic.
    row = assert_insert(await execute(owner, TAG_ENTITY_ASSIGN, {"tagEntity": target}))
    assert_typename_with_error(await run(owner, TAG_DELETE, **key), code=ErrorCodes.TAG_CONFLICT)
    assert await visible_assignments(Groups, owner, target["entityId"]) == [row["id"]]
    assert_delete(await run(owner, TAG_DELETE, id=tag["id"], lastchange=updated["lastchange"]))
    assert await visible_assignments(Groups, university, target["entityId"]) == []


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_group_tag_is_not_personal_for_its_author_explicit(Groups):
    """Tag skupiny patří skupině: autor po odchodu ztratí přístup, zůstane mu jen vlastní přiřazení."""
    run, execute = Groups.run, Groups.execute
    group = str(uuid.uuid4())
    author, colleague, university = Groups(group), Groups(group), Groups(admin=True)
    tag = assert_insert(await run(author, TAG_INSERT, name="pytest-left", label="L", rbacobjectId=group))
    key = {"id": tag["id"], "lastchange": tag["lastchange"]}
    assert_typename_with_error(await run(author, TAG_UPDATE_BY_OWNER, **key, label="x"), code=ErrorCodes.TAG_NOT_OWNER)

    entity = {"entityId": str(uuid.uuid4()), "entityTypeId": str(uuid.uuid4()), "tagId": tag["id"]}
    own = assert_insert(await execute(author, TAG_ENTITY_ASSIGN, {"tagEntity": entity}))
    other = assert_insert(await execute(colleague, TAG_ENTITY_ASSIGN, {"tagEntity": entity}))
    assert set(await visible_assignments(Groups, author, entity["entityId"])) == {own["id"], other["id"]}

    Groups.members[author["id"]].clear()
    assert await visible_labels(Groups, author, tag["id"]) == []
    assert_not_found(await run(author, TAG_GROUP_UPDATE, **key, label="x"))
    assert await visible_assignments(Groups, author, entity["entityId"]) == [own["id"]]
    detail = await execute(author, "query Q($id: UUID!) { tagEntityById(id: $id) { id tag { id label } } }", {"id": own["id"]})
    assert detail["data"]["tagEntityById"] == {"id": own["id"], "tag": None}

    assert_delete(await execute(author, TAG_ENTITY_UNASSIGN, {"tagEntity": {"id": own["id"], "lastchange": own["lastchange"]}}))
    assert_delete(await execute(university, TAG_ENTITY_UNASSIGN_BY_ADMIN, {"tagEntity": {"id": other["id"], "lastchange": other["lastchange"]}}))
    assert_delete(await run(university, TAG_DELETE, **key))


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_hidden_tag_cannot_be_read_by_any_path_explicit(Groups):
    run, execute = Groups.run, Groups.execute
    group = str(uuid.uuid4())
    member, stranger, university = Groups(group), Groups(), Groups(admin=True)
    tag_type = assert_insert(await execute(university, TAG_TYPE_INSERT, {"tagType": {"name": "pytest visibility"}}))
    secret = assert_insert(await run(member, TAG_INSERT, name="pytest-secret", label="Tajné", typeId=tag_type["id"], rbacobjectId=group))
    public = assert_insert(await run(university, TAG_INSERT, name="pytest-public", label="Veřejné", typeId=tag_type["id"]))
    entity = {"entityId": str(uuid.uuid4()), "entityTypeId": str(uuid.uuid4())}
    hidden = assert_insert(await execute(member, TAG_ENTITY_ASSIGN, {"tagEntity": {**entity, "tagId": secret["id"]}}))
    shown = assert_insert(await execute(member, TAG_ENTITY_ASSIGN, {"tagEntity": {**entity, "tagId": public["id"]}}))

    query = """
    query Paths($type: UUID!, $tag: UUID!, $row: UUID!, $entity: UUID!, $refs: [_Any!]!) {
      tagById(id: $tag) { id label }
      tagEntityById(id: $row) { id tagId }
      tagPage(limit: 100, where: {type_id: {_eq: $type}}) { id tagEntities(limit: 100) { id } }
      firstPage: tagPage(limit: 1, where: {type_id: {_eq: $type}}, orderby: "name") { id }
      anyOf: tagPage(limit: 100, where: {_or: [{id: {_eq: $tag}}, {type_id: {_eq: $type}}]}) { id }
      tagEntityPage(limit: 100, where: {entity_id: {_eq: $entity}}) { id tag { label } }
      tagTypeById(id: $type) { tags(limit: 100) { id } }
      _entities(representations: $refs) { ... on TagGQLModel { id label } ... on TagEntityGQLModel { id tagId } }
    }
    """
    variables = {
        "type": tag_type["id"], "tag": secret["id"], "row": hidden["id"], "entity": entity["entityId"],
        "refs": [{"__typename": "TagGQLModel", "id": secret["id"]}, {"__typename": "TagEntityGQLModel", "id": hidden["id"]}],
    }

    async def read(user):
        result = await execute(user, query, copy.deepcopy(variables))  # Strawberry z refs odebírá __typename
        assert result.get("errors") is None, result
        return result["data"]

    data = await read(stranger)
    assert data["tagById"] is None and data["tagEntityById"] is None
    assert data["_entities"] == [None, None]
    assert data["tagPage"] == [{"id": public["id"], "tagEntities": [{"id": shown["id"]}]}]
    assert data["firstPage"] == data["anyOf"] == [{"id": public["id"]}]
    assert data["tagEntityPage"] == [{"id": shown["id"], "tag": {"label": "Veřejné"}}]
    assert data["tagTypeById"]["tags"] == [{"id": public["id"]}]

    for user in (member, university):
        data = await read(user)
        assert data["tagById"]["label"] == "Tajné"
        assert data["tagEntityById"]["tagId"] == secret["id"]
        assert data["_entities"] == [{"id": secret["id"], "label": "Tajné"}, {"id": hidden["id"], "tagId": secret["id"]}]
        for rows in (data["tagPage"], data["anyOf"], data["tagTypeById"]["tags"]):
            assert {row["id"] for row in rows} == {secret["id"], public["id"]}
        assert {row["id"] for row in data["tagEntityPage"]} == {hidden["id"], shown["id"]}

    # Skrytý tag nejde přiřadit ani podstrčit do vlastního přiřazení.
    denied = await execute(stranger, TAG_ENTITY_ASSIGN, {"tagEntity": {**entity, "tagId": secret["id"]}})
    assert_typename_with_error(denied, code=ErrorCodes.TAG_ENTITY_TAG_NOT_FOUND)
    own = assert_insert(await execute(stranger, TAG_ENTITY_ASSIGN, {"tagEntity": {**entity, "tagId": public["id"]}}))
    swapped = await execute(stranger, TAG_ENTITY_UPDATE, {"tagEntity": {"id": own["id"], "lastchange": own["lastchange"], "tagId": secret["id"]}})
    assert_typename_with_error(swapped, code=ErrorCodes.TAG_ENTITY_TAG_NOT_FOUND)

    for row in (hidden, shown, own):
        assert_delete(await execute(university, TAG_ENTITY_UNASSIGN_BY_ADMIN, {"tagEntity": {"id": row["id"], "lastchange": row["lastchange"]}}))
    for tag in (secret, public):
        assert_delete(await run(university, TAG_DELETE, id=tag["id"], lastchange=tag["lastchange"]))
    assert_delete(await execute(university, TAG_TYPE_DELETE, {"tagType": {"id": tag_type["id"], "lastchange": tag_type["lastchange"]}}))


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_tags_are_not_returned_when_membership_is_unknown_explicit(Groups, explicit_gql_context):
    async def broken_ug_client(query, variables):
        raise ConnectionError("ug down")

    explicit_gql_context["ug_client"] = broken_ug_client
    result = await Groups.execute(Groups(), "{ tagPage { id } }", {})
    assert not (result.get("data") or {}).get("tagPage")
    assert "membership could not be verified" in str(result["errors"])


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_tag_update_by_admin_moves_group_explicit(Groups):
    run = Groups.run
    group_a, group_b = str(uuid.uuid4()), str(uuid.uuid4())
    alice, bob, university = Groups(group_a), Groups(group_b), Groups(admin=True)
    tag = assert_insert(await run(alice, TAG_INSERT, name="pytest-move", label="L", rbacobjectId=group_a))

    # Člen skupiny tag přesunout nesmí, ani do skupiny, ve které sám je.
    for user, assert_denied in ((alice, assert_not_authorized), (bob, assert_not_found)):
        assert_denied(await run(user, TAG_UPDATE_BY_ADMIN, id=tag["id"], lastchange=tag["lastchange"], rbacobjectId=group_b))

    renamed = assert_update(await run(university, TAG_UPDATE_BY_ADMIN, id=tag["id"], lastchange=tag["lastchange"], name="pytest-moved"))
    assert (renamed["name"], renamed["label"], renamed["rbacobjectId"]) == ("pytest-moved", "L", group_a)

    moved = assert_update(await run(university, TAG_UPDATE_BY_ADMIN, id=tag["id"], lastchange=renamed["lastchange"], rbacobjectId=group_b))
    assert (moved["rbacobjectId"], moved["createdbyId"]) == (group_b, alice["id"])

    # Po přesunu rozhoduje nová skupina.
    assert_not_found(await run(alice, TAG_GROUP_UPDATE, id=tag["id"], lastchange=moved["lastchange"], label="x"))
    updated = assert_update(await run(bob, TAG_GROUP_UPDATE, id=tag["id"], lastchange=moved["lastchange"], label="B"))

    back = assert_update(await run(university, TAG_UPDATE_BY_ADMIN, id=tag["id"], lastchange=updated["lastchange"], rbacobjectId=None))
    assert back["rbacobjectId"] == str(TAG_RBACOBJECT_ID)
    assert_delete(await run(university, TAG_DELETE, id=tag["id"], lastchange=back["lastchange"]))


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_university_tags_require_role_not_membership_explicit(Groups):
    """Členství v Univerzitě nestačí, jinak by společný číselník mohl měnit každý její člen."""
    run = Groups.run
    member, university = Groups(TAG_RBACOBJECT_ID), Groups(admin=True)
    for group in ({}, {"rbacobjectId": str(TAG_RBACOBJECT_ID)}):
        assert_not_authorized(await run(member, TAG_INSERT, name="pytest-university", **group))

    tag = assert_insert(await run(university, TAG_INSERT, name="pytest-university"))
    assert_not_authorized(await run(member, TAG_GROUP_UPDATE, id=tag["id"], lastchange=tag["lastchange"], label="x"))
    assert_not_authorized(await run(member, TAG_DELETE, id=tag["id"], lastchange=tag["lastchange"]))
    assert_delete(await run(university, TAG_DELETE, id=tag["id"], lastchange=tag["lastchange"]))


@pytest.mark.explicit
@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [ConnectionError("ug down"), {"errors": [{"message": "x"}], "data": None}, {"data": {"me": None}}])
async def test_gql_tag_insert_is_denied_when_membership_is_unknown_explicit(Groups, explicit_gql_context, failure):
    async def broken_ug_client(query, variables):
        if isinstance(failure, Exception):
            raise failure
        return failure

    group = str(uuid.uuid4())
    user = Groups(group)
    explicit_gql_context["ug_client"] = broken_ug_client
    assert_typename_with_error(await Groups.run(user, TAG_INSERT, name="pytest-unknown", rbacobjectId=group))


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_used_group_tag_is_deleted_only_by_admin_explicit(Groups):
    run, execute = Groups.run, Groups.execute
    group = str(uuid.uuid4())
    author, colleague, university = Groups(group), Groups(group), Groups(admin=True)
    tag = assert_insert(await run(author, TAG_INSERT, name="pytest-used", rbacobjectId=group))
    key = {"id": tag["id"], "lastchange": tag["lastchange"]}
    entity = {"entityId": str(uuid.uuid4()), "entityTypeId": str(uuid.uuid4()), "tagId": tag["id"]}
    for user in (author, colleague):
        assert_insert(await execute(user, TAG_ENTITY_ASSIGN, {"tagEntity": entity}))

    for user in (author, colleague):
        assert_typename_with_error(await run(user, TAG_DELETE, **key), code=ErrorCodes.TAG_HAS_ASSIGNMENTS)
    assert len(await visible_assignments(Groups, author, entity["entityId"])) == 2

    assert_delete(await run(university, TAG_DELETE, **key))
    assert await visible_labels(Groups, university, tag["id"]) == []
    assert await visible_assignments(Groups, university, entity["entityId"]) == []


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_group_manages_assignments_with_its_tags_explicit(Groups):
    """Eva označí úkol tagem katedry a odjede; kolega tag vymění nebo odebere."""
    run, execute = Groups.run, Groups.execute
    group, other_group = str(uuid.uuid4()), str(uuid.uuid4())
    eva, petr, karel, university = Groups(group), Groups(group, other_group), Groups(), Groups(admin=True)

    async def new_tag(user, name, scope=None):
        return assert_insert(await run(user, TAG_INSERT, name=f"pytest-{name}", rbacobjectId=scope))

    review, done = await new_tag(eva, "review", group), await new_tag(eva, "done", group)
    foreign, personal = await new_tag(petr, "foreign", other_group), await new_tag(petr, "mine", petr["id"])
    public = await new_tag(university, "public")

    async def assign(user, tag):
        return assert_insert(await execute(user, TAG_ENTITY_ASSIGN, {"tagEntity": {"entityId": str(uuid.uuid4()), "entityTypeId": str(uuid.uuid4()), "tagId": tag["id"]}}))

    async def change(user, row, tag, mutation=TAG_ENTITY_UPDATE_BY_GROUP):
        return await execute(user, mutation, {"tagEntity": {"id": row["id"], "lastchange": row["lastchange"], "tagId": tag["id"]}})

    async def remove(user, row, mutation=TAG_ENTITY_UNASSIGN_BY_GROUP):
        return await execute(user, mutation, {"tagEntity": {"id": row["id"], "lastchange": row["lastchange"]}})

    row = await assign(eva, review)
    # Mimo skupinu přiřazení neexistuje a vlastnické mutace kolegovi nepatří.
    assert_not_found(await change(karel, row, public))
    assert_not_found(await remove(karel, row))
    assert_typename_with_error(await change(petr, row, done, TAG_ENTITY_UPDATE), code=ErrorCodes.TAG_ENTITY_NOT_OWNER)
    # Tag, který by Eva nemusela vidět, kolega použít nesmí.
    for tag in (foreign, personal):
        assert_typename_with_error(await change(petr, row, tag), code=ErrorCodes.TAG_ENTITY_OTHER_GROUP)

    updated = assert_update(await change(petr, row, done))
    assert (updated["tagId"], updated["ownerId"], updated["changedbyId"]) == (done["id"], eva["id"], petr["id"])
    assert_typename_with_error(await change(petr, row, review), code=ErrorCodes.TAG_ENTITY_CONFLICT)
    assert_typename_with_error(await remove(petr, row), code=ErrorCodes.TAG_ENTITY_CONFLICT)
    assert_delete(await remove(petr, updated))

    # U univerzitního tagu rozhoduje dál jen vlastník a správce.
    shared = await assign(eva, public)
    assert_not_authorized(await change(petr, shared, done))
    assert_not_authorized(await remove(petr, shared))
    assert_delete(await remove(eva, shared, TAG_ENTITY_UNASSIGN))

    # Po odchodu ze skupiny kolega o právo přijde.
    last = await assign(eva, review)
    Groups.members[petr["id"]].discard(group)
    assert_not_found(await remove(petr, last))

    for tag in (review, done, foreign, personal, public):
        assert_delete(await run(university, TAG_DELETE, id=tag["id"], lastchange=tag["lastchange"]))


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_assign_reports_entity_which_cannot_be_tagged_explicit(Groups, monkeypatch):
    run, execute = Groups.run, Groups.execute
    user, university = Groups(), Groups(admin=True)
    tag = assert_insert(await run(university, TAG_INSERT, name="pytest-target"))
    monkeypatch.setattr(TaggableEntities, "ensure_taggable", REAL_ENSURE_TAGGABLE)

    async def nothing(ctx, entity, entity_id):
        return None

    monkeypatch.setattr(TaggableEntities, "_load_entity", nothing)
    entity = {"entityId": str(uuid.uuid4()), "tagId": tag["id"]}
    project_type = str(next(iter(TaggableEntities.TAGGABLE_ENTITIES)))
    for type_id, code in ((str(uuid.uuid4()), ErrorCodes.TAG_ENTITY_TYPE_NOT_SUPPORTED), (project_type, ErrorCodes.TAG_ENTITY_TARGET_NOT_FOUND)):
        denied = await execute(user, TAG_ENTITY_ASSIGN, {"tagEntity": {**entity, "entityTypeId": type_id}})
        assert_typename_with_error(denied, code=code)
    assert await visible_assignments(Groups, university, entity["entityId"]) == []
    assert_delete(await run(university, TAG_DELETE, id=tag["id"], lastchange=tag["lastchange"]))


UNIVERSITY_ADMIN = {"id": str(TAG_ADMIN_ROLETYPE_ID), "name": "administrátor"}


@pytest.mark.parametrize("role, expected", [
    ({"roletype": UNIVERSITY_ADMIN}, True),
    ({"roletype": {**UNIVERSITY_ADMIN, "name": "správce"}}, True),
    ({"roletype": {"id": str(uuid.uuid4()), "name": "administrátor"}}, False),
    ({"roletype": None}, False),
    # Role bez dat hlásí UG jako `valid: false`, přestože platí; rozhodují data.
    ({"roletype": UNIVERSITY_ADMIN, "valid": False, "startdate": None, "enddate": None}, True),
    ({"roletype": UNIVERSITY_ADMIN, "startdate": "2020-01-01T00:00:00", "enddate": "2999-01-01T00:00:00"}, True),
    ({"roletype": UNIVERSITY_ADMIN, "enddate": "2020-01-01T00:00:00"}, False),
    ({"roletype": UNIVERSITY_ADMIN, "startdate": "2999-01-01T00:00:00+00:00"}, False),
])
def test_tag_admin_is_recognized_by_valid_role_id(role, expected):
    assert is_tag_admin([role]) is expected


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_admin_mutations_deny_role_with_same_name_explicit(SchemaExecutor, AsUser):
    """Roli stejného jména s jiným ID si může v UG založit kdokoli, kdo spravuje typy rolí."""
    AsUser(ADMIN)
    tag, tag_type = await insert_tag(SchemaExecutor, name="pytest-role-id"), await insert_tag_type(SchemaExecutor, name="pytest role id")
    key, type_key = ({"id": row["id"], "lastchange": row["lastchange"]} for row in (tag, tag_type))

    AsUser(make_user("administrátor"))
    for mutation, variables in (
        (TAG_INSERT, {"tag": {"name": "pytest-denied"}}),
        (TAG_UPDATE_BY_ADMIN, {"tag": key}),
        (TAG_DELETE, {"tag": key}),
        (TAG_TYPE_INSERT, {"tagType": {"name": "pytest-denied"}}),
        (TAG_TYPE_UPDATE, {"tagType": type_key}),
        (TAG_TYPE_DELETE, {"tagType": type_key}),
        (TAG_USER_CLEANUP, {"user": {"id": str(uuid.uuid4())}}),
    ):
        assert_not_authorized(await SchemaExecutor(mutation, variables))

    AsUser(ADMIN)
    assert_delete(await SchemaExecutor(TAG_DELETE, {"tag": key}))
    assert_delete(await SchemaExecutor(TAG_TYPE_DELETE, {"tagType": type_key}))


TAG_USER_CLEANUP = """
mutation Cleanup($user: TagUserCleanupInputGQLModel!) {
  tagUserCleanup(user: $user) {
    __typename
    ... on TagUserCleanupGQLModel { userId deletedTags deletedAssignments }
    ... on TagGQLModelDeleteError { msg code location }
  }
}
"""


@pytest.mark.explicit
@pytest.mark.asyncio
async def test_gql_admin_cleans_up_after_user_who_left_explicit(Groups, explicit_gql_context):
    run, execute = Groups.run, Groups.execute
    group = str(uuid.uuid4())
    eva, colleague, university = Groups(group), Groups(group), Groups(admin=True)
    memberships = explicit_gql_context["ug_client"]

    async def ug_client(query, variables):
        if "groupById" not in query:
            return await memberships(query, variables)
        stamp = "2026-01-01T00:00:00" if variables["id"] == group else None
        return {"data": {"groupById": {"id": variables["id"], "created": stamp, "lastchange": stamp}}}

    explicit_gql_context["ug_client"] = ug_client

    async def new_tag(user, name, scope=None):
        return assert_insert(await run(user, TAG_INSERT, name=f"pytest-{name}", rbacobjectId=scope))

    personal, shared, public = await new_tag(eva, "mine", eva["id"]), await new_tag(eva, "group", group), await new_tag(university, "public")
    entity = {"entityId": str(uuid.uuid4()), "entityTypeId": str(uuid.uuid4())}
    rows = {}
    for user, tag in ((eva, personal), (eva, shared), (eva, public), (colleague, public)):
        rows[user["id"], tag["id"]] = assert_insert(await execute(user, TAG_ENTITY_ASSIGN, {"tagEntity": {**entity, "tagId": tag["id"]}}))["id"]

    async def cleanup(user, id):
        return await execute(user, TAG_USER_CLEANUP, {"user": {"id": id}})

    # Úklid nesmí spustit nikdo jiný, ani uživatel sám pro sebe, a ID skupiny neprojde ani správci.
    for user in (eva, colleague):
        assert_not_authorized(await cleanup(user, eva["id"]))
    assert_typename_with_error(await cleanup(university, group), code=ErrorCodes.TAG_CLEANUP_NOT_USER)
    assert len(await visible_assignments(Groups, university, entity["entityId"])) == 4

    result = await cleanup(university, eva["id"])
    assert result.get("errors") is None, result
    assert result["data"]["tagUserCleanup"] == {"__typename": "TagUserCleanupGQLModel", "userId": eva["id"], "deletedTags": 1, "deletedAssignments": 2}

    assert await visible_labels(Groups, university, personal["id"]) == []
    kept = {rows[eva["id"], shared["id"]], rows[colleague["id"], public["id"]]}
    assert set(await visible_assignments(Groups, university, entity["entityId"])) == kept

    for tag in (shared, public):
        assert_delete(await run(university, TAG_DELETE, id=tag["id"], lastchange=tag["lastchange"]))
