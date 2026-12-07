# gql_metadata / Tags

Subgraf pro systém uživatelských tagů, které lze přiřazovat k libovolným entitám informačního systému
(např. `Project A` → „Důležité“, „K projednání“).

Autoři: Lukáš Kalenský, Jan Jasanský. Vychází ze vzorového projektu `gql_evolution`, větev `2026`.

## Datový model (1. PD – databázová vrstva)

| Tabulka | Model | Popis |
|---|---|---|
| `tagtypes` | `TagTypeModel` | Číselník typů tagů jako strom (`parent_id`), např. Tagy → Priorita / Stav / Projekt / Kategorie |
| `tags` | `TagModel` | Definice tagu: `name`, `label`, `color`, `description`, `type_id` → `tagtypes` |
| `tag_entities` | `TagEntityModel` | Přiřazení tagu k entitě: `entity_id`, `entity_type_id`, `tag_id` → `tags`, `owner_id` |

Modely jsou v `src/DBDefinitions/Domain_Tags/`, demo data v `systemdata.json`
(`tagtypes` se importují vždy jako číselník, `tags` a `tag_entities` jen s `DEMODATA=True`).
Testy DB vrstvy: `tests/db/test_TagTypeModel.py`, `tests/db/test_TagModel.py`, `tests/db/test_TagEntityModel.py`.

## Deníček

### 2026-10-05
- Nastavení repozitáře a prostředí (commity `hesla`, `zkouska siren`).

### 2026-10-08
- Zprovoznění dev containeru a nástroje Coder (`Pridani do dev Container a zprovozneni Codera`, `Coder`).

### 2026-10-12
- Přidány DB modely `TagModel` a `TagEntityModel` v doméně `Domain_Tags`, export přes `src/DBDefinitions`.
- Demo data: 10 tagů a 10 přiřazení (včetně scénáře Project A → Důležité, K projednání) v `systemdata.json`.
- Testy modelů nad in-memory SQLite a nad CLI `src/DBDefinitions/main.py`.
- Úprava importu dat do databáze (`pro import databaze`).

### 2026-10-15
- Doplněn číselník typů tagů `TagTypeModel` jako strom (požadavek „typy implementujte jako stromy“), `TagModel.type_id`.
- Seed: odstraněna výjimka, která importovala tagy i bez `DEMODATA`; číselník `tagtypes` se importuje automaticky díky sufixu `TypeModel`.
- Testy stromu typů a seedu s/bez demo dat.

### 2026-10-20 – 2026-10-21
- Práce na nástroji Coder (`.CoderDefinitions/main2.py`, lokální varianta `main3.py`).

### 2026-10-22
- Prezentace k 1. PD (`prezentace_1PD.md`), úprava demo dat v `systemdata.json`.

### 2026-11-04 – 2026-11-12 (2. PD – vrstva služeb, větev `2pd-vrstva-sluzeb`)
- Dataloadery `TagTypeModel`, `TagModel`, `TagEntityModel` v `LoaderMap`; testy služeb nad in-memory SQLite (`tests/services/conftest.py`).
- Slovník chybových kódů (UUID) `ServiceDefinitions/Domain_Tags/ErrorCodes.py`.
- Společný základ `BaseTagService`: kódované chyby, kontrola `lastchange` u update i delete.
- `TagTypeService`: strom typů bez cyklů, typ nelze smazat, pokud má podtypy nebo tagy.
- `TagService`: kontrola existence typu, tag nelze smazat, pokud je přiřazený.
- `TagEntityService`: `AssignTag` (vlastníkem je přihlášený uživatel, bez duplicit), `UnassignTag` (smí jen vlastník), `ReadByEntity`, `ReadByTag`.
- Oprava `relationship` v modelech tagů (loader je načítá bez lazy dotazu), oprava seed testů podle ID v `systemdata.json`.
- Služby zaregistrovány v `ServiceRegistry`, větev sloučena do `2026`.
- Průběžná úprava nástroje Coder (commit `Coder`).

### 2026-11-24 (GraphQL vrstva)
- Nová doména `GraphTypeDefinitions/Domain_Tags/` napojená do kořenových `Query` a `Mutation`:
  - `TagTypeGQLModel`: `tagTypeById`, `tagTypePage`, `tagTypeInsert/Update/Delete`, vazby `parent`, `children`, `tags`.
  - `TagGQLModel`: `tagById`, `tagPage`, `tagInsert/Update/Delete`, vazby `type`, `tagEntities`.
  - `TagEntityGQLModel`: `tagEntityById`, `tagEntityPage`, `tagEntityAssign`, `tagEntityUnassign`, vazby `tag`, `owner`.
- Oprávnění: správa typů a tagů vyžaduje globální roli z `Domain_Tags/permissions.py`, přiřazovat tagy smí každý přihlášený uživatel.
- Oprava `BaseGQLModel.from_db`: plní deklarovaná skalární pole z načteného řádku, aby `ScalarResolver` dostal hodnotu cizího klíče (dřív vztahy vracely `null`, týkalo se i Events).
- Externí stuby `UserGQLModel` a `StateGQLModel` dostaly `resolve_reference` (dřív padalo `owner` / `user`).
- Testy: `tests/graphql/test_tag_gql_explicit.py` (CRUD, strom, konflikty `lastchange`, blokované mazání, chybějící role, scénář Project A, odebrání jen vlastníkem) a unit test `from_db`.

### 2026-12-03 (úprava historie)
- Z popisů commitů 2. PD odstraněn automaticky přidávaný řádek `Co-Authored-By: Claude`, kód se nezměnil.
- Historie přepsána a pomocí force push nahrána do větví `2026`, `2pd-vrstva-sluzeb` a `graphql-vrstva-tagu`, commity 2. PD a všechny pozdější proto mají nové hashe.
- Kdo má repozitář naklonovaný, musí se přepnout na novou historii (`git fetch && git reset --hard origin/2026`).
- V nastavení Claude Code vypnuté přidávání tohoto řádku do dalších commitů a PR.

### Otevřené problémy
- Testy ze šablony, které vyžadují běžící PostgreSQL (`postgres_gql`), lokálně bez docker compose nejdou spustit.
- 2 unit testy `BaseService.ExecuteServiceMethod` ze šablony selhávají i bez našich změn.
- `entity_type_id` a `owner_id` jsou zatím jen UUID bez vazby (entity a uživatelé patří jiným subgrafům).
- Název role pro správu typů a tagů je zatím provizorní (`administrátor`), čeká na potvrzení.
- Přiřazení tagu nejde upravit, jen odebrat a přiřadit znovu (služba nemá operaci update).

---

# Event boilerplate project

Demonstrační boilerplate pro doménu `Event / EventInvitation` podle funkčního vzoru ze `src.zip`.

## Zásady

- GQL vrstva nesmí importovat DB vrstvu ani typově odkazovat na DB modely.
- Pro decoupling mezi vrstvami se používají `Protocol` kontrakty v `src/common/protocols.py`.
- `LoaderMap`, services a GQL typy jsou explicitně definované.
- `EventInvitation` je vazba `Event - User` se stavem pozvánky/účasti.
- `UserGQLModel` je externí federovaná entita pro Apollo Federation.
- `StateGQLModel` je také externí federovaná entita, protože stav pozvánky typicky patří do UG / state-machine subgrafu.
- Page resolvery vždy používají `whereType` definovaný přes `@createInputs2`.
- Mutace používají `BaseService.ExecuteServiceMethod` a `CreateErrorCallback`, aby resolver neobsahoval lokální zpracování výjimek.
- `BaseGQLModel.from_dataclass()` zůstává kompatibilní název, ale interně volá `from_db()` a ukládá původní entitu do `_dbdata` bez `dataclasses.asdict()`.


## Závislost na `uoishelpers`

Projekt pracuje s balíkem `uoishelpers` z repozitáře:

```text
https://github.com/hrbolek/uoishelpers/archive/4e41615436d6effbe248d8503e4df373549bcec3.zip
```

Závislost je uvedená přímo v `pyproject.toml`:

```toml
'uoishelpers @ https://github.com/hrbolek/uoishelpers/archive/4e41615436d6effbe248d8503e4df373549bcec3.zip'
```

Boilerplate proto nepřidává lokální náhražky pro `uoishelpers`. Používá importy ve stejném stylu jako funkční vzor, například:

```python
from uoishelpers.dataloaders.LoaderMapBase import LoaderMapBase
from uoishelpers.dataloaders.IDLoader import IDLoader
from uoishelpers.gqlpermissions import OnlyForAuthentized
from uoishelpers.resolvers import PageResolver, createInputs2
```

Závislost je připnutá na konkrétní commit, aby instalace i CI používaly stejnou verzi.

## Vrstvy

```text
DBDefinitions/
  Domain_Events/
    EventModel.py
    EventInvitationModel.py

Dataloaders/
  __init__.py        # explicitní LoaderMap

ServiceDefinitions/
  Domain_Events/
    EventService.py
    EventInvitationService.py

GraphTypeDefinitions/
  BaseGQLModel.py    # _dbdata + LoaderName kontrakt
  Domain_Events/
    EventGQLModel.py
    EventInvitationGQLModel.py
  Domain_UG/
    UserGQLModel.py  # externí federovaná entita
    StateGQLModel.py # externí federovaná entita
```

## Studenti typicky doplní

1. DB model do `DBDefinitions/Domain_X`.
2. Explicitní položku v `LoaderMap`.
3. Service třídu do `ServiceDefinitions/Domain_X`.
4. GQL typ bez importu DB vrstvy.
5. `InputFilter` přes `@createInputs2`.
6. Query přes `PageResolver(... whereType=...)`.
7. Mutace přes `ExecuteServiceMethod`.

## Spuštění Coder

```bash
python .CoderDefinitions/main.py
```