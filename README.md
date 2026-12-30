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

## GraphQL API

Endpoint je `/gql`.

| Typ | Dotazy | Mutace | Vazby |
|---|---|---|---|
| `TagTypeGQLModel` | `tagTypeById`, `tagTypePage` | `tagTypeInsert`, `tagTypeUpdate`, `tagTypeDelete` | `parent`, `children`, `tags` |
| `TagGQLModel` | `tagById`, `tagPage` | `tagInsert`, `tagUpdate`, `tagUpdateByOwner`, `tagUpdateByAdmin`, `tagDelete`, `tagUserCleanup` | `type`, `tagEntities` |
| `TagEntityGQLModel` | `tagEntityById`, `tagEntityPage` | `tagEntityAssign`, `tagEntityUpdate`, `tagEntityUnassign`, `tagEntityUpdateByGroup`, `tagEntityUnassignByGroup`, `tagEntityUpdateByAdmin`, `tagEntityUnassignByAdmin` | `tag`, `owner` |

- Tag je podle `rbacobjectId` univerzitní (vidí ho každý přihlášený), skupinový (vidí ho členové skupiny) nebo osobní (`rbacobjectId` je ID uživatele, vidí ho jen on). Role `administrátor` na skupině Univerzita vidí i osobní tagy.
- Kdo vidí tag, vidí i jeho přiřazení. Vlastní přiřazení vidí uživatel vždy. Skrytý záznam se chová, jako by neexistoval (pravidla v `ServiceDefinitions/Domain_Tags/TagAccess.py`).
- Přiřadit jde jen tag, který uživatel vidí.
- Typy tagů spravuje jen `administrátor`.
- `tagDelete`: člen skupiny smaže její nepoužitý tag, vlastník svůj osobní tag i s přiřazeními a `administrátor` jakýkoli tag i s přiřazeními.
- `tagInsert`: tag patří existující skupině, jejímž je uživatel platným členem podle UG, nebo přímo jemu (`rbacobjectId`, výchozí je Univerzita). Tagy Univerzity zakládá jen role `administrátor`. Nová skupina se nezakládá.
- `tagUpdate`: člen skupiny, ke které tag patří (u tagů Univerzity role `administrátor`), mění `name`, `label`, `color`, `description`, `typeId`.
- `tagUpdateByOwner`: vlastník mění svůj osobní tag. Tag skupiny patří skupině, ne tomu, kdo ho založil.
- `tagUpdateByAdmin`: role `administrátor` na Univerzitě, mění vše a navíc přesouvá tag do jiné skupiny.
- Vlastník smí ve svém přiřazení vyměnit tag (`tagEntityUpdate`) nebo přiřazení odebrat (`tagEntityUnassign`). Označenou entitu ani vlastníka změnit nejde.
- Přiřazení se skupinovým tagem smí měnit a odebírat i členové té skupiny (mutace `...ByGroup`), výměna je možná jen za tag stejné skupiny nebo Univerzity.
- Jakékoli přiřazení smí měnit a odebírat role `administrátor` na skupině Univerzita (mutace `...ByAdmin`).
- Tentýž vlastník může mít tag u entity jen jednou (unikátní omezení `uq_tag_entities_owner_entity_tag`).
- `tagUserCleanup`: role `administrátor` uklidí po uživateli, který odešel. Smaže jeho osobní tagy i s přiřazeními a jeho přiřazení s univerzitními tagy, tagy skupin a přiřazení s nimi zůstanou. ID skupiny operace odmítne, a když to UG nepotvrdí, nesmaže nic.
- Update a delete vyžadují aktuální `lastchange`. Řádek se před kontrolou zamkne, takže ze dvou současných změn projde jen první a druhá skončí konfliktem (stejně jako čekání na zámek delší než 3 s).
- Role `administrátor` se pozná podle ID typu role (`TAG_ADMIN_ROLETYPE_ID` v `Domain_Tags/permissions.py`) a musí právě platit, na názvu nezáleží.

Označit jde jen entita, kterou uživatel vidí. Server se na ni jeho jménem zeptá služby, které patří; když neodpoví, přiřazení odmítne.
Další druh se přidá v `ServiceDefinitions/Domain_Tags/TaggableEntities.py`.

| Druh | `entityTypeId` | Dotaz | Adresa služby |
|---|---|---|---|
| projekt | `f78e9144-32c5-48b5-9b34-a36266949e4d` | `projectById` | `GQL_PROJECTS_ENDPOINT_URL` (výchozí `http://gql_projects:8000/gql`) |
| událost | `3b9f5c1e-7d24-4a86-b0e3-52c8a1f6d907` | `eventById` | `GQL_OFFICE_ENDPOINT_URL` (výchozí `http://gql_office:8000/gql`) |
| předmět | `c06e2d74-91ab-4f35-8c1d-e7b4093f5a62` | `subjectById` | `GQL_GRANTING_ENDPOINT_URL` (výchozí `http://gql_granting:8000/gql`) |
| studijní plán | `8a41d7f3-2c5e-4b90-a6f8-1d39e05bc274` | `studyPlanById` | `GQL_GRANTING_ENDPOINT_URL` |

Přiřazení tagu k entitě (vlastníkem je přihlášený uživatel):

```graphql
mutation Assign($tagEntity: TagEntityInsertGQLModel!) {
  tagEntityAssign(tagEntity: $tagEntity) {
    __typename
    ... on TagEntityGQLModel { id lastchange tag { label color } }
    ... on TagEntityGQLModelInsertError { msg code }
  }
}
```

Proměnné: `{"tagEntity": {"entityId": "<uuid>", "entityTypeId": "<uuid>", "tagId": "<uuid>"}}`

Tagy konkrétní entity:

```graphql
query TagsOfEntity($where: TagEntityInputFilter) {
  tagEntityPage(limit: 100, where: $where) { id tag { label color } }
}
```

Proměnné: `{"where": {"entity_id": {"_eq": "<uuid>"}}}`

## Spuštění a testy

```bash
pip install -r requirements.txt
pip install -r requirements-dev.txt   # zvlášť, viz Otevřené problémy
POSTGRES_HOST=localhost:5432 DEMODATA=True uvicorn main:app --reload --port 8000
```

Server potřebuje běžící PostgreSQL, tabulky si při startu vytvoří a naplní sám. Pro přihlášení potřebuje také běžící UG subgraf.

| Proměnná | Výchozí hodnota | Význam |
|---|---|---|
| `POSTGRES_HOST` | `postgres_gql:5432` | adresa databáze |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | `postgres`, `example`, `data` | přístup k databázi |
| `CONNECTION_STRING` | – | pokud je zadaný, nahradí proměnné `POSTGRES_*` |
| `DEMODATA` | vypnuto | `True` naimportuje i demo data |
| `DEMO` | vypnuto | `True` vypne kontrolu přihlášení u `OnlyForAuthentized`, jen pro vývoj |
| `GQLUG_ENDPOINT_URL` | – | endpoint UG (uživatel a role) |
| `ENABLE_EVENTS` | `True` | `False` vypne ukázkovou doménu Events (dotazy, mutace i tabulky) |

Testy se spouští příkazem `pytest`. Část z nich potřebuje běžící PostgreSQL.

## Nasazení do stacku hk2026

Ve složce `_uois`:

```bash
docker build -t gql_evolution:latest <cesta k repozitáři>
docker compose -f docker-compose.hk2026.yml -f <cesta k repozitáři>/docker-compose.hk2026.override.yml up -d
```

Subgraf běží na portu `33007` a Apollo ho skládá s `ug`, `office`, `granting` a `projects`.
Eventy ve stacku vlastní `gql_office`, proto je u nás nastaveno `ENABLE_EVENTS=False`.

Workflow `.github/workflows/docker.yml` po pushi do větve `2026` sestaví image a nahraje ho na Docker Hub
(vyžaduje secrets `DOCKERHUB_USERNAME` a `DOCKERHUB_TOKEN`).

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

### 2026-12-03 (nasazení v Dockeru)
- Upravený `Dockerfile` a workflow pro publikaci image na Docker Hub, nový `docker-compose.hk2026.override.yml`.
- Nové typy tagů a tagy se vážou na RBAC objekt kořenové skupiny „Univerzita“ (`Domain_Tags/permissions.py`).
- Nástroj Coder: varianta pro `gpt-oss` a benchmark nad `EventType`.

### 2026-12-03 (úprava historie)
- Z popisů commitů 2. PD odstraněn automaticky přidávaný řádek `Co-Authored-By: Claude`, kód se nezměnil.
- Historie přepsána a pomocí force push nahrána do větví `2026`, `2pd-vrstva-sluzeb` a `graphql-vrstva-tagu`, commity 2. PD a všechny pozdější proto mají nové hashe.
- Kdo má repozitář naklonovaný, musí se přepnout na novou historii (`git fetch && git reset --hard origin/2026`).
- V nastavení Claude Code vypnuté přidávání tohoto řádku do dalších commitů a PR.

### 2026-12-04 (opravy pro federaci a nasazení)
- Image obsahuje `systemdata.json`, bez něj nešla naimportovat data.
- Seed importuje tabulky v pořadí podle cizích klíčů (`tagtypes` → `tags` → `tag_entities`).
- Přepínač `ENABLE_EVENTS` (`src/common/features.py`), protože dva subgrafy se stejnými poli Apollo nesestaví.
- Apollo čeká, až bude subgraf ve stavu `healthy`.
- Kompatibilita se supergrafem: vazby `createdby`, `changedby`, `rbacobject` v `BaseGQLModel`, externí stub `RBACObjectGQLModel`, ze `StateGQLModel` odstraněno nepoužité externí pole `name`.
- Dotazy `...ById` vrací pro neexistující záznam `null`.
- `BaseService` doplňuje `createdby_id` a `changedby_id` podle přihlášeného uživatele.

### 2026-12-28 (úpravy a správa přiřazení tagů)
- `tagEntityUpdate` pro vlastníka, `tagEntityUpdateByAdmin` a `tagEntityUnassignByAdmin` pro správce (např. úklid po uživateli, který odešel).
- Unikátní omezení `uq_tag_entities_owner_entity_tag` na `tag_entities`. `create_all` ho do existující tabulky nepřidá, je potřeba ho doplnit ručně:
  `ALTER TABLE tag_entities ADD CONSTRAINT uq_tag_entities_owner_entity_tag UNIQUE (owner_id, entity_id, tag_id);`

### 2026-12-28 (tagy ve skupinách)
- Tag lze založit v existující skupině, smí to její členové (členství se ověřuje dotazem do UG); tagy bez skupiny patří Univerzitě a vyžadují roli.
- `tagUpdate` ověřuje členství ve skupině tagu, nové mutace `tagUpdateByOwner` a `tagUpdateByAdmin`.

### 2026-12-30 (viditelnost a osobní tagy)
- Tagy a přiřazení se filtrují podle práv ve všech čteních (seznam, podle ID, vazby, federace) i při načtení před mutací; filtr stránek je v SQL.
- Osobní tagy, `tagUpdateByOwner` platí nově jen pro ně. Autor skupinového tagu po odchodu ze skupiny ztrácí přístup.
- Mazání tagů členy skupiny, administrátor maže i použité tagy. Nové mutace `tagEntityUpdateByGroup` a `tagEntityUnassignByGroup`.
- Při `tagEntityAssign` se ověřuje druh a existence entity u služby, které patří (projekt, událost, předmět, studijní plán).
- Když UG neodpoví, tagy se nevrátí a operace skončí chybou.
- Úklid po uživateli `tagUserCleanup`.
- Zamykání řádků při změně a mazání, testy souběhu nad PostgreSQL v `tests/services/test_tag_concurrency.py`.
- Správce se pozná podle ID typu role místo názvu, prošlé a budoucí role neplatí.
- Zkouška s přihlášením proti UG ve stacku odhalila dvě chyby, které testy s falešnou UG nevidí:
  - `graphql-core` 3.3 rozbil zjišťování rolí v `uoishelpers`, proto je v závislostech omezený na `<3.3`.
  - Nepřihlášený dostal od knihovny prázdného uživatele a prošel kontrolou. Tagy a `BaseGQLModel` nově používají `GraphTypeDefinitions/OnlyForAuthentized.py`.

### Otevřené problémy
- Doména Events (ve stacku vypnutá) používá u svých polí dál `OnlyForAuthentized` z knihovny, které pustí i nepřihlášeného.
- Subgrafy projects, office a granting zatím vrací záznamy i bez přihlášení. Ověření při `tagEntityAssign` proto pozná existenci a druh entity, ale kdo ji smí vidět, neomezí, dokud to neomezí ony.
- Bez běžícího PostgreSQL (`postgres_gql`) skončí 31 testů chybou připojení, včetně GraphQL testů tagů (stav k 2026-12-07: 190 prošlo, 2 selhaly).
- 2 unit testy `BaseService.ExecuteServiceMethod` ze šablony selhávají (`tests/test_base_service_unit.py`).
- `entity_type_id` a `owner_id` jsou zatím jen UUID bez vazby (entity a uživatelé patří jiným subgrafům).
- `requirements-dev.txt` odkazuje na větev `main` balíku `uoishelpers`, ostatní soubory na pevný commit. Instalace obou souborů jedním příkazem (tak ji dělá i `.github/workflows/test.yml`) končí `ResolutionImpossible`.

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