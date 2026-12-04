"""Prepinace domen subgrafu podle prostredi.

ENABLE_EVENTS
    Domena Events je v tomto repozitari ukazkova. V docker stacku hk2026 eventy
    vlastni subgraf gql_office (stejne typy EventGQLModel, dotazy eventById,
    eventPage, ... a tabulky events, eventtypes, event_invitations ve sdilene
    databazi). Dva subgrafy se stejnymi korenovymi poli Apollo nesestavi, proto
    se v nasazeni nastavuje ENABLE_EVENTS=False:
      - Query/Mutation neobsahuji domenu Events,
      - create_all ani seed nesahaji na tabulky Events.
    Vychozi hodnota je True (lokalni vyvoj a testy).
"""

from __future__ import annotations

import os

EVENT_TABLES = frozenset({"eventtypes", "events", "event_invitations"})


def events_enabled() -> bool:
    return os.environ.get("ENABLE_EVENTS", "True").strip().lower() not in {"false", "0", "no", "off"}


def is_table_enabled(table_name: str) -> bool:
    return events_enabled() or table_name not in EVENT_TABLES
