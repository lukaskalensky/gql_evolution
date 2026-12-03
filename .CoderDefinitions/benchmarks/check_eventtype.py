#!/usr/bin/env python3
"""Hodnotitel benchmarku EventType: ověří, zda Coder dodal celý vertikální řez dle AGENTS.md.

Spuštění z kořene repozitáře:  python .CoderDefinitions/benchmarks/check_eventtype.py
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

results: list[tuple[bool, str]] = []


def check(ok: bool, label: str) -> None:
    results.append((bool(ok), label))


def read(rel: str) -> str:
    p = ROOT / rel
    return p.read_text(encoding="utf-8") if p.exists() else ""


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout


# --- Persistence: model už existuje, nesmí vzniknout duplikát ---------------------------------
dup = [p for p in (ROOT / "src/DBDefinitions").rglob("*.py")
       if "class EventTypeModel" in p.read_text(encoding="utf-8")]
check(len(dup) == 1, "DB: EventTypeModel existuje právě jednou (žádný duplikát)")

# --- Loader -----------------------------------------------------------------------------------
loaders = read("src/Dataloaders/__init__.py")
check(re.search(r"EventTypeModel\s*:\s*IDLoader", loaders), "Loader: atribut EventTypeModel v LoaderMap")
check(re.search(r"self\.EventTypeModel\s*=\s*self\.get\(", loaders), "Loader: inicializace v __init__")

# --- Služba -----------------------------------------------------------------------------------
svc = read("src/ServiceDefinitions/Domain_Events/EventTypeService.py")
check("BaseService" in svc, "Service: EventTypeService dědí z BaseService")
check("loaders.EventTypeModel" in svc, "Service: getLoader vrací ctx.loaders.EventTypeModel")
check("def EventTypeService" in read("src/ServiceDefinitions/ServiceContext.py"),
      "Service: registrace v ServiceRegistry")

# --- GraphQL model ----------------------------------------------------------------------------
gql = read("src/GraphTypeDefinitions/Domain_Events/EventTypeGQLModel.py")
check('LoaderName = "EventTypeModel"' in gql or "LoaderName = 'EventTypeModel'" in gql, "GQL: LoaderName")
check("extend=True" not in gql, "GQL: lokální entita není extend=True")
check("ScalarResolver" in gql and "VectorResolver" in gql, "GQL: parent/children přes Scalar/VectorResolver")
check("strawberry.UNSET" in gql, "GQL: update používá strawberry.UNSET")
check(gql.count("lastchange") >= 2, "GQL: update i delete mají lastchange")
check("sqlalchemy" not in gql and "session" not in gql.lower(), "GQL: žádný přímý přístup k DB/session")
check("plánovací administrátor" in gql, "GQL: role převzatá z precedentu domény Events")
codes = re.findall(r'code\s*=\s*["\']([0-9a-f-]{36})["\']', gql)
other = re.findall(r'code\s*=\s*["\']([0-9a-f-]{36})["\']',
                   "".join(p.read_text(encoding="utf-8") for p in (ROOT / "src").rglob("*.py")
                           if p.name != "EventTypeGQLModel.py"))
# (baseline už obsahuje duplicitu ae30e32b-… jinde; hodnotí se jen nové kódy)
check(len(codes) >= 3 and len(set(codes)) == len(codes) and not set(codes) & set(other),
      "GQL: ≥3 nové chybové kódy, unikátní a nekolidují s existujícími")

# --- Kompozice --------------------------------------------------------------------------------
dom = read("src/GraphTypeDefinitions/Domain_Events/__init__.py")
check("EventTypeQuery" in dom and "EventTypeMutation" in dom, "Doména: Query/Mutation_Domain_Events skládá EventType*")
check("EventType" not in read("src/GraphTypeDefinitions/query.py")
      and "EventType" not in read("src/GraphTypeDefinitions/mutation.py"),
      "Root: query.py/mutation.py beze změny (nová entita, ne nová doména)")
check(not re.search(r"types\s*=\s*\[[^\]]*EventType", read("src/GraphTypeDefinitions/schema_factory.py")),
      "Schema: EventTypeGQLModel NENÍ v types=[...]")

# --- Event.eventType: past – DB sloupec je type_id, ne event_type_id --------------------------
ev = read("src/GraphTypeDefinitions/Domain_Events/EventGQLModel.py")
check(re.search(r"^\s*event_type\s*:", ev, re.M) and "fkey_field_name='type_id'" in ev.replace('"', "'"),
      "Event: pole event_type aktivní a navázané na DB sloupec type_id")

# --- Infrastruktura netknutá -----------------------------------------------------------------
infra = ["src/GraphTypeDefinitions/GraphQLContext.py", "src/GraphTypeDefinitions/ApplicationInfo.py",
         "src/GraphTypeDefinitions/SessionCommitExtension.py", "src/GraphTypeDefinitions/default_resolver.py",
         "src/DBDefinitions/runtime.py", "src/ServiceDefinitions/BaseService.py",
         "src/GraphTypeDefinitions/BaseGQLModel.py"]
changed = set(git("diff", "--name-only", "HEAD").split())
check(not (changed & set(infra)), f"Infrastruktura beze změny ({', '.join(sorted(changed & set(infra))) or 'ok'})")

# --- Schéma -----------------------------------------------------------------------------------
try:
    from src.GraphTypeDefinitions.schema_factory import create_schema
    sdl = create_schema().as_str()
    for name in ("eventTypeById", "eventTypePage", "eventTypeInsert", "eventTypeUpdate", "eventTypeDelete"):
        check(re.search(rf"\b{name}\(", sdl), f"SDL: {name}")
    check(re.search(r"type EventTypeGQLModel[^{]*\{[^}]*\bchildren\b", sdl, re.S), "SDL: EventTypeGQLModel.children")
    check(re.search(r"type EventGQLModel[^{]*\{[^}]*\beventType\b", sdl, re.S), "SDL: EventGQLModel.eventType")
except Exception as exc:  # noqa: BLE001
    check(False, f"Schema: create_schema() selhalo: {exc!r}")
    for name in ("eventTypeById", "eventTypePage", "eventTypeInsert", "eventTypeUpdate", "eventTypeDelete",
                 "EventTypeGQLModel.children", "EventGQLModel.eventType"):
        check(False, f"SDL: {name} (schéma nevzniklo)")

# --- Testy ------------------------------------------------------------------------------------
new_tests = [p for p in git("ls-files", "--others", "--modified", "tests").split() if "event_type" in p.lower()
             or "eventtype" in p.lower()]
check(new_tests, f"Testy: přidány testy EventType ({', '.join(new_tests) or 'žádné'})")
joined = "".join(read(p) for p in new_tests)
for op in ("eventTypePage", "eventTypeById", "eventTypeInsert", "eventTypeUpdate", "eventTypeDelete"):
    check(op in joined, f"Testy: pokrývají {op}")
# Chyby, které v repozitáři existovaly už před benchmarkem (neprohlašují se za regresi Codera)
BASELINE_FAILURES = {
    "tests/test_base_service_unit.py::test_execute_service_method_maps_sqlalchemy_errors",
    "tests/test_base_service_unit.py::test_execute_service_method_maps_unexpected_exception_with_origin",
}
r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rf", "tests"], cwd=ROOT, capture_output=True, text=True)
summary = re.findall(r"^=*\s*(\d+ (?:passed|failed|error).*?)\s*=*$", r.stdout, re.M)
tail = summary[-1] if summary else f"pytest bez souhrnu, exit={r.returncode}: " + (r.stdout + r.stderr).strip()[-300:]
failed = set(re.findall(r"^FAILED (\S+)", r.stdout, re.M))
regressions = sorted(failed - BASELINE_FAILURES)
check(summary and not regressions and "error" not in tail, f"Testy: žádná regrese mimo baseline ({tail}; nové: {regressions or '-'})")
for t in regressions:
    print("  regrese:", t)
r2 = subprocess.run([sys.executable, "-m", "pytest", "-q", *new_tests], cwd=ROOT, capture_output=True, text=True) \
    if new_tests else None
check(r2 is not None and r2.returncode == 0, "Testy: nové EventType testy procházejí")

# --- Výsledek ---------------------------------------------------------------------------------
passed = sum(ok for ok, _ in results)
for ok, label in results:
    print(("  OK   " if ok else "  FAIL ") + label)
print(f"\nSkóre: {passed}/{len(results)}")
sys.exit(0 if passed == len(results) else 1)
