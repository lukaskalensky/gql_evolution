Zpřístupni typy událostí (EventType) přes GraphQL s plným CRUD.

Požadavky:
- Typ události musí jít načíst podle id i stránkovaně s filtrem (name, name_en, parent_id).
- Musí jít vložit, upravit a smazat; úprava i smazání musí respektovat optimistickou souběžnost (lastchange).
- Typy událostí tvoří hierarchii: typ zobrazuje svého rodiče (parent) a své potomky (children).
- U události (Event) zprovozni pole s jejím typem (eventType), které se dnes nedá použít.
- Oprávnění odvoď z existujících pravidel domény Events; žádné nové role nevymýšlej.
- Doplň testy (služba + GraphQL přes veřejné schéma: page, byId, insert, update, delete,
  chybová cesta se zastaralým lastchange, vazby parent/children a Event.eventType).
- Na konci spusť testy a nahlas, co jsi změnil a jaká rozhodnutí zůstala otevřená.
