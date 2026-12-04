"""
Regresni test poradi seedovani.

V Postgresu (docker stack) se cizi klice vynucuji, v SQLite testech ne. Pokud by
seed vkladal `tags` pred `tagtypes` nebo `tag_entities` pred `tags`, v produkci by
start selhal na FK constraint. Test proto overuje samotne poradi predane do
ImportModels, nezavisle na databazi.
"""

from __future__ import annotations

import pytest

import src.DBDefinitions.seed as seed


class _FakeSession:
    bind = None


@pytest.mark.asyncio
async def test_seed_imports_parent_tables_before_dependent(monkeypatch):
    captured: list[str] = []

    async def fake_import_models(session_maker, models, json_data):
        captured.extend(model.__tablename__ for model in models)

    monkeypatch.setattr(seed, "ImportModels", fake_import_models)
    monkeypatch.setenv("DEMODATA", "True")

    await seed.init_database_data(_FakeSession(), get_demodata=lambda: {})

    for parent, child in [
        ("tagtypes", "tags"),
        ("tags", "tag_entities"),
        ("eventtypes", "events"),
        ("events", "event_invitations"),
    ]:
        assert captured.index(parent) < captured.index(child), captured
