"""
Rezim nasazeni ve stacku hk2026: ENABLE_EVENTS=False.

Eventy tam vlastni gql_office. Nas subgraf je nesmi publikovat (Apollo by
neslozil dva subgrafy se stejnymi korenovymi poli) a nesmi sahat na jejich
tabulky ve sdilene databazi.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import src.DBDefinitions.seed as seed
from src.common.features import EVENT_TABLES, events_enabled

ROOT = Path(__file__).resolve().parents[1]

PROBE = """
import json, sys
from src.GraphTypeDefinitions.schema_factory import create_schema
schema = create_schema(extensions=[])
query = schema.get_type_by_name("Query")
mutation = schema.get_type_by_name("Mutation")
print("@@" + json.dumps({
    "query": [f.name for f in query.fields],
    "mutation": [f.name for f in mutation.fields],
    "types": sorted(schema.schema_converter.type_map.keys()),
}))
"""


def _probe_schema(enable_events: str) -> dict:
    env = {**os.environ, "ENABLE_EVENTS": enable_events}
    result = subprocess.run([sys.executable, "-c", PROBE], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr[-2000:]
    line = next(line for line in result.stdout.splitlines() if line.startswith("@@"))
    return json.loads(line[2:])


def test_schema_without_events_has_only_tags():
    schema = _probe_schema("False")
    assert not [name for name in schema["query"] if name.startswith("event")], schema["query"]
    assert not [name for name in schema["mutation"] if name.startswith("event")], schema["mutation"]
    assert not [name for name in schema["types"] if name.startswith("Event")]
    assert {"tag_by_id", "tag_page", "tag_type_page", "tag_entity_page"} <= set(schema["query"])
    assert {"tag_insert", "tag_type_insert", "tag_entity_assign"} <= set(schema["mutation"])


def test_schema_with_events_by_default():
    schema = _probe_schema("True")
    assert "event_by_id" in schema["query"]
    assert "tag_by_id" in schema["query"]


class _FakeSession:
    bind = None


@pytest.mark.asyncio
async def test_seed_skips_event_tables_when_disabled(monkeypatch):
    captured: list[str] = []

    async def fake_import_models(session_maker, models, json_data):
        captured.extend(model.__tablename__ for model in models)

    monkeypatch.setattr(seed, "ImportModels", fake_import_models)
    monkeypatch.setenv("DEMODATA", "True")
    monkeypatch.setenv("ENABLE_EVENTS", "False")
    assert events_enabled() is False

    await seed.init_database_data(_FakeSession(), get_demodata=lambda: {})

    assert not EVENT_TABLES & set(captured), captured
    assert {"tagtypes", "tags", "tag_entities"} <= set(captured)
