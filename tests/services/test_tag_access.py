import uuid

import pytest

from src.DBDefinitions import TagModel
from src.ServiceDefinitions.Domain_Tags.TagAccess import TAG_RBACOBJECT_ID, TagAccess, VisibleTagLoader

ME, OTHER, GROUP, FOREIGN = (uuid.uuid4() for _ in range(4))
SCOPES = {'none': None, 'university': TAG_RBACOBJECT_ID, 'group': GROUP, 'mine': ME, 'foreign': FOREIGN, 'others': OTHER}
MEMBER = TagAccess(user_id=ME, group_ids=frozenset({GROUP, TAG_RBACOBJECT_ID}))
CASES = [
    (TagAccess(), {'none', 'university'}, set()),
    (TagAccess(user_id=ME), {'none', 'university', 'mine'}, {'mine'}),
    (MEMBER, {'none', 'university', 'group', 'mine'}, {'group', 'mine'}),
    (TagAccess(user_id=ME, is_admin=True), set(SCOPES), set(SCOPES)),
]


@pytest.mark.parametrize('access, seen, edited', CASES)
def test_rules(access, seen, edited):
    assert {name for name, scope in SCOPES.items() if access.can_see(scope)} == seen
    assert {name for name, scope in SCOPES.items() if access.can_edit(scope)} == edited


@pytest.mark.asyncio
@pytest.mark.parametrize('access, seen, edited', CASES)
async def test_sql_filter_matches_rules(tag_ctx, access, seen, edited):
    for name, scope in SCOPES.items():
        await tag_ctx.Services.TagService.Create(ctx=tag_ctx, entity=TagModel(name=name, rbacobject_id=scope))

    async def get_access():
        return access

    rows = await VisibleTagLoader(tag_ctx.loaders, get_access).page(limit=100)
    assert {row.name for row in rows} == seen


def test_visible_loader_does_not_expose_unfiltered_reads(tag_ctx):
    loader = VisibleTagLoader(tag_ctx.loaders, None)
    assert not any(hasattr(loader, name) for name in ('filter_by', 'execute_select', 'load_many'))
