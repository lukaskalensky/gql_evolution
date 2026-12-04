"""
Kompatibilita SDL s ostatnimi subgrafy stacku hk2026 (ug, office, granting, projects).

Apollo (Federation v2) supergraf nesestavi, pokud:
  - stub externi entity oznaci pole @external a nikde ho nepouzije (EXTERNAL_UNUSED),
  - nas typ implementuje BaseGQLModel bez poli, ktera interface ma v ostatnich
    subgrafech (INTERFACE_FIELD_NO_IMPLEM): createdby, changedby, rbacobject.
Overeno skutecnou kompozici (@apollo/composition) proti SDL bezicich subgrafu.
"""

from __future__ import annotations

import re

from src.GraphTypeDefinitions.schema_factory import create_schema


def _sdl() -> str:
    sdl = create_schema(extensions=[]).as_str()
    return re.sub(r'"""(.|\n)*?"""', "", sdl)


def _block(sdl: str, header: str) -> list[str]:
    match = re.search(re.escape(header) + r"[^{]*\{(.*?)\n\}", sdl, re.S)
    assert match, f"{header} not found in SDL"
    return [line.strip() for line in match.group(1).splitlines() if line.strip()]


def test_external_stubs_expose_only_key():
    sdl = _sdl()
    for stub in ("UserGQLModel", "StateGQLModel", "RBACObjectGQLModel"):
        assert _block(sdl, f"type {stub} ") == ["id: UUID! @external"], stub


def test_base_interface_matches_other_subgraphs():
    sdl = _sdl()
    fields = {line.split(":")[0] for line in _block(sdl, "interface BaseGQLModel")}
    assert {"createdby", "changedby", "rbacobject"} <= fields
    for type_name in ("TagGQLModel", "TagTypeGQLModel", "TagEntityGQLModel"):
        type_fields = {line.split("(")[0].split(":")[0] for line in _block(sdl, f"type {type_name} ")}
        assert {"createdby", "changedby", "rbacobject"} <= type_fields, type_name
