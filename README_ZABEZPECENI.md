# GraphQL a jeho zabezpečení – subgraf Tags

Tagy jsou štítky („Důležité“, „K projednání“), které si uživatelé přiřazují k projektům, událostem,
předmětům a studijním plánům. Tento dokument vysvětluje, jak naše GraphQL funguje a kdo v něm co smí.

**Hlavní myšlenka:** GraphQL má jediný endpoint a klient si sám skládá, co chce číst. Nestačí proto hlídat
adresu, práva se musí kontrolovat u každého dotazu, každé vazby a každé změny. A vždy na serveru.

## 1. GraphQL v kostce

| Pojem | Význam | Příklad u nás |
|---|---|---|
| Typ | jaká data existují | `TagGQLModel`, `TagTypeGQLModel`, `TagEntityGQLModel` |
| Query | čtení | `tagPage`, `tagById` |
| Mutation | změna | `tagInsert`, `tagEntityAssign` |
| Resolver | funkce, která pole naplní | načtení typu tagu |
| Vazba | přechod na další objekt | tag → `tagEntities` → `owner` |
| Federace | víc služeb tvoří jedno API | uživatele dodá UG, tagy my |

Klient dostane přesně to, o co si řekne:

```graphql
query {
  tagPage(limit: 5) {
    label
    color
    type { name }
    tagEntities { entityId }
  }
}
```

**Tři typy dat:** typ tagu (strom číselníku, např. Priorita) → tag („Důležité“) → přiřazení (kdo dal který tag
ke které entitě).

## 2. Cesta požadavku

```text
prohlížeč ──► přihlašovací brána ──► Apollo ──► náš subgraf ──► PostgreSQL
                                                   │
                                                   ├──► UG: kdo to je, jaké má role a skupiny
                                                   └──► projekty / události / výuka: existuje označovaná entita?
```

Uvnitř subgrafu projde požadavek několika vrstvami:

| # | Vrstva | Otázka | Kde v kódu |
|---|---|---|---|
| 1 | Přihlášení | Kdo jsi? | `WhoAmIExtension`, `OnlyForAuthentized` |
| 2 | Viditelnost | Smíš o záznamu vědět? | `TagAccess.py` |
| 3 | Oprávnění | Smíš ho změnit? | `Domain_Tags/permissions.py` |
| 4 | Pravidla domény | Dává změna smysl? | `ServiceDefinitions/Domain_Tags/` |
| 5 | Databáze | Nezměnil ho mezitím někdo? | zámek řádku, `lastchange`, cizí klíče |

Když jedna vrstva řekne ne, k dalším se požadavek nedostane a nic se neuloží.

## 3. Kdo je kdo

| Uživatel | Jak ho poznáme |
|---|---|
| Nepřihlášený | UG ho podle tokenu nezná |
| Přihlášený | UG vrátí jeho ID |
| Člen skupiny | platné členství ve skupině v UG |
| Vlastník | jeho ID je u osobního tagu nebo u přiřazení |
| Administrátor | platná role administrátor na skupině Univerzita |

- Uživatele určuje vždy server podle tokenu. Klient nemůže poslat „jsem někdo jiný“.
- Administrátora poznáme podle **ID typu role**, ne podle názvu. Název jde změnit nebo napodobit.
- Role musí právě platit. Bývalý administrátor už práva nemá.

## 4. Komu patří tag

Rozhoduje jediné pole, `rbacobjectId`. RBAC (*role-based access control*) je řízení přístupu podle rolí,
RBAC objekt je to, vůči čemu se role ověřuje.

| Druh tagu | `rbacobjectId` | Vidí ho | Mění ho |
|---|---|---|---|
| Univerzitní | Univerzita nebo prázdné | každý přihlášený | administrátor |
| Skupinový | ID skupiny | členové a administrátor | členové a administrátor |
| Osobní | ID uživatele | jen on a administrátor | jen on a administrátor |

**Proč nestačí členství v Univerzitě?** Jejím členem je prakticky každý, takže by společné tagy mohl měnit kdokoli.

## 5. Kdo co smí

| Operace | Přihlášený | Vlastník | Člen skupiny | Administrátor |
|---|:---:|:---:|:---:|:---:|
| Číst univerzitní tagy | ✅ | ✅ | ✅ | ✅ |
| Založit osobní tag | ✅ | ✅ | ✅ | ✅ |
| Založit a upravit tag skupiny | – | – | ✅ | ✅ |
| Spravovat univerzitní tagy | – | – | – | ✅ |
| Spravovat typy tagů | – | – | – | ✅ |
| Přesunout tag do jiné skupiny | – | – | – | ✅ |
| Smazat nepoužitý tag | – | ✅ svůj osobní | ✅ své skupiny | ✅ |
| Smazat použitý tag i s přiřazeními | – | ✅ svůj osobní | – | ✅ |
| Přiřadit tag, který vidí | ✅ | ✅ | ✅ | ✅ |
| Změnit nebo odebrat přiřazení | – | ✅ své | ✅ s tagem své skupiny | ✅ |
| Uklidit po uživateli, který odešel | – | – | – | ✅ |

**Proč má jedna operace víc mutací?** `tagEntityUpdate` je pro vlastníka, `...ByGroup` pro člena skupiny
a `...ByAdmin` pro administrátora. Každá má jedno jasné pravidlo, které se dobře čte i testuje.

## 6. Zabezpečení čtení

Skrytý záznam se chová, **jako by neexistoval**. Chyba „na tento tag nemáš právo“ by totiž prozradila, že existuje.

Ke stejnému tagu vede víc cest a filtr musí platit na všech:

| Cesta | Příklad |
|---|---|
| seznam | `tagPage` |
| podle ID | `tagById(id: ...)` |
| vazba | `tagTypePage { tags { label } }` |
| jiná služba přes federaci | `_entities` |
| načtení před změnou | `tagUpdate` na cizí tag |

Proto není v jednotlivých resolverech, ale v loaderu, přes který GraphQL tagy a přiřazení načítá. Na novou vazbu
se tak nedá zapomenout. Seznamy filtruje přímo SQL, jinak by počet řádků na stránce prozradil, že je něco skryté.

## 7. Zabezpečení změn

Každá mutace deklaruje svá pravidla přímo u sebe:

```python
@strawberry.mutation(
    permission_classes=[OnlyForAuthentized],               # 1. přihlášení
    extensions=[
        TagAccessExtension[...](rule=TagAccess.can_edit),  # 4. smí to?
        TagGroupRbacProviderExtension[...](),              # 3. komu tag patří
        LoadDataExtension[...](),                          # 2. načti tag (jen viditelný)
    ],
)
async def tag_update(...):
```

Extensions se vyhodnocují **odspodu**. Teprve když všechny projdou, zavolá se služba, která tag uloží.

Další pojistky:
- **Vlastník tagu se bere z databáze, ne ze vstupu.** Jinak by klient poslal ID své skupiny a změnil cizí tag.
- **Interní pole nejsou v API.** Autora změny a vlastníka přiřazení doplní server.
- **Označit jde jen entita, kterou uživatel vidí.** Server se jeho jménem zeptá služby, které entita patří.
- **Člen skupiny nevymění kolegovi tag za takový, který by kolega nemusel vidět.**

## 8. Dva lidé najednou

Každý záznam má `lastchange`, čas poslední změny. Kdo mění nebo maže, pošle hodnotu, kterou naposledy viděl.

```text
Eva  čte tag (lastchange 10:00)
Petr čte tag (lastchange 10:00)
Eva  uloží změnu    ► v pořádku, lastchange je teď 10:05
Petr uloží změnu    ► konflikt, musí si tag načíst znovu
```

Kdyby oba uložili ve stejný okamžik, kontrola sama nestačí. Server si proto řádek nejdřív **zamkne** a až potom
porovnává. Čekání na zámek je omezené na 3 sekundy, aby se požadavky nezablokovaly.

## 9. Když něco selže, přístup se zamítne

| Situace | Co se stane |
|---|---|
| UG neodpoví na dotaz na role nebo členství | práva se neodhadují, operace skončí chybou |
| Služba s projektem neodpoví | tag se nepřiřadí |
| Změna selže uprostřed | nic se neuloží, transakce se vrátí |
| Administrátor zadá do úklidu ID skupiny | odmítne se, jinak by smazal její tagy |

Chyby mají stálý kód (UUID, seznam je v `ErrorCodes.py`). Klient tak pozná důvod, aniž by viděl detaily databáze.

## 10. Uživatel odejde

- **Ze skupiny:** ztratí práva k jejím tagům, i k těm, které založil. Zůstanou mu osobní tagy a vlastní přiřazení.
- **Z univerzity:** administrátor spustí `tagUserCleanup`. Smažou se jeho osobní tagy s přiřazeními a jeho přiřazení
  s univerzitními tagy. Tagy skupin zůstanou, skupina je dál používá.

## 11. Živá ukázka

Vyžaduje nasazenou aktuální verzi subgrafu. Přihlášení je na <http://localhost:33001>,
dotazy se píšou do GraphiQL na <http://localhost:33001/graphiql/>.

**1. Běžný uživatel (`planner.admin@world.com`) nesmí založit univerzitní tag** – vrátí chybu `you are not authorized`:

```graphql
mutation {
  tagInsert(tag: { label: "Ukázka" }) {
    __typename
    ... on TagGQLModel { id label lastchange }
    ... on TagGQLModelInsertError { msg code }
  }
}
```

**2. Osobní tag založit smí.** Místo `MOJE_ID` patří hodnota z `query { me { id } }`:

```graphql
mutation {
  tagInsert(tag: { label: "Moje poznámka", rbacobjectId: "MOJE_ID" }) {
    __typename
    ... on TagGQLModel { id label lastchange }
    ... on TagGQLModelInsertError { msg code }
  }
}
```

**3. Jiný uživatel (`auditor@world.com`) ho nevidí** – vrátí `null`, stejně jako pro vymyšlené ID:

```graphql
query {
  tagById(id: "ID_TAGU") { label }
}
```

**4. Administrátor (`john.newbie@world.com`) ho vidí** – stejný dotaz vrátí název tagu.

**5. Úklid – nevynechat.** Přihlásit se zpět jako první uživatel a tag smazat, `null` znamená úspěch:

```graphql
mutation {
  tagDelete(tag: { id: "ID_TAGU", lastchange: "LASTCHANGE" }) { msg code }
}
```

## 12. Jak víme, že to funguje

- **Automatické testy** zkouší hlavně zakázané cesty: cizí skupinu, skrytý tag všemi cestami, prošlou roli,
  roli se stejným názvem a jiným ID, výpadek UG.
- **Test souběhu** posílá čtyři změny naráz nad skutečnou PostgreSQL. Projde právě jedna, bez zámku test selže.
- **Zkouška proti skutečné UG** odhalila dvě chyby, které testy s falešnou UG neviděly: nepřihlášený prošel kontrolou
  a nová verze knihovny rozbila zjišťování rolí. Obě jsou opravené.

## 13. Známá omezení

- Projekty, události a výuka zatím vrací záznamy i bez přihlášení. Poznáme, že entita existuje, ale ne kdo ji smí vidět.
- Neomezujeme hloubku dotazu ani velikost stránky, velmi složitý dotaz může server zatížit.
- Schéma je veřejně čitelné. Data nechrání jeho utajení, ale kontrola práv.
- Neukládáme historii změn, jen kdo a kdy záznam změnil naposledy.
- `DEMO=True` vypíná kontrolu přihlášení, v nasazení musí být `False`.

## 14. Otázky, které mohou padnout

**Proč nestačí skrýt tlačítko ve frontendu?**
Dotaz může poslat kdokoli přímo na `/gql`. Frontend je pohodlí, bezpečnost je na serveru.

**Jaký je rozdíl mezi autentizací a autorizací?**
Autentizace zjišťuje, kdo jsi. Autorizace, co smíš.

**Proč se role ověřují v UG, a ne u nás?**
Uživatele, skupiny a role spravuje jedna služba. Kopie u nás by zastarala a odebraná role by dál platila.

**Vidí administrátor i osobní tagy?**
Ano, jinak by po odchodu uživatele neměl kdo uklidit. Osobní tag je soukromý vůči ostatním uživatelům, ne vůči správci.
