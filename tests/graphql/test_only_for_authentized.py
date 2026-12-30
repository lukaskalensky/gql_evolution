import types

import pytest
from uoishelpers.gqlpermissions.RolePermissionSchemaExtension import GetUserRolesForRBACQuery, build_batch_query_with_ast

from src.GraphTypeDefinitions.OnlyForAuthentized import OnlyForAuthentized


@pytest.mark.asyncio
@pytest.mark.parametrize('demo, user, allowed', [
    ('False', {'id': '1'}, True),
    ('False', {}, False),  # takhle vypadá nepřihlášený uživatel po WhoAmIExtension
    ('False', {'id': None}, False),
    ('True', {}, True),
])
async def test_only_user_known_to_ug_is_allowed(monkeypatch, demo, user, allowed):
    monkeypatch.setenv('DEMO', demo)
    info = types.SimpleNamespace(context={'user': user}, _field=types.SimpleNamespace(type=None))
    permission = OnlyForAuthentized()
    assert await permission.has_permission(None, info) is allowed
    if not allowed:
        assert permission.on_unauthorized() is None


def test_role_query_can_be_built_with_installed_graphql_core():
    """Testy s falešnými rolemi tenhle dotaz obchází; s graphql-core 3.3 padá a nikdo nemá žádnou roli."""
    assert 'item1: rbacById(id: "x")' in build_batch_query_with_ast(GetUserRolesForRBACQuery, ['x'])
