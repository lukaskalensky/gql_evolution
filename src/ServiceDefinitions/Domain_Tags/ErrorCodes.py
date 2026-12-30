"""Slovník chybových kódů služeb domény Tags: UUID kódu -> popis chyby."""

TAG_TYPE_NOT_FOUND = '9fcaa606-eab2-4a77-8f3e-1a237f6224dc'
TAG_TYPE_CONFLICT = '9a1e9fef-fc40-4789-823f-beba9723bb87'
TAG_TYPE_PARENT_NOT_FOUND = 'd8c49b51-2278-4b30-a1f2-11958c35cef1'
TAG_TYPE_CYCLE = '27211a6b-9d95-4d47-9052-9942f58fb170'
TAG_TYPE_HAS_CHILDREN = '39bc0107-6e99-4b48-9a9f-077ecca1d0b7'
TAG_TYPE_HAS_TAGS = 'c13c3238-f1d8-41ef-aead-b4a61215da43'
TAG_NOT_FOUND = 'd6ba9b9d-d649-4a8b-af69-85030e7fdad5'
TAG_CONFLICT = '05831589-381c-4dea-9988-fd68ddf75e3e'
TAG_USER_REQUIRED = '8d2f6a17-0b5c-4e93-b1d8-95c7e3a4026f'
TAG_MEMBERSHIP_UNKNOWN = 'e3a95d07-6c1f-4b82-9d40-57f8b2c61ea9'
TAG_NOT_OWNER = 'c5e81b40-7a96-4d2c-8f03-1be6d9470a52'
TAG_CLEANUP_NOT_USER = '4be7f093-26d5-4a1c-b8e9-70c3d15fa682'
TAG_CLEANUP_UNVERIFIED = 'd90c5a3e-81f7-4b64-9e2d-a6f4387b10c5'
TAG_TYPE_REFERENCE_NOT_FOUND = 'f2613d78-5f45-42e5-88a3-189797d81efd'
TAG_HAS_ASSIGNMENTS = '1668c263-a446-4457-afbd-88c6cebc3a83'
TAG_ENTITY_NOT_FOUND = '7f7338a5-43ca-447f-bfd0-dd6a22b1cb2e'
TAG_ENTITY_CONFLICT = '30923b3d-2ace-4088-b72d-fb38e6392a99'
TAG_ENTITY_TAG_NOT_FOUND = '7fd571ea-392d-45af-a79a-f56c33f64c81'
TAG_ENTITY_INVALID_INPUT = '75ae4be1-2a31-4e2b-be7e-7a5cf269e058'
TAG_ENTITY_USER_REQUIRED = '1c965f5e-c461-4881-81a7-ab46f158d516'
TAG_ENTITY_NOT_OWNER = '5b693bc1-5b34-4071-bb8e-f9e0f1f79932'
TAG_ENTITY_TYPE_NOT_SUPPORTED = '17e4b9c2-5a8d-4f06-93b7-d0c61fa82e45'
TAG_ENTITY_TARGET_NOT_FOUND = 'e95c30a8-4d1b-47f2-8a6e-2fb7d8140c93'
TAG_ENTITY_TARGET_UNVERIFIED = '60d8f27b-b3e1-4c59-a274-9e15c7430bfa'
TAG_ENTITY_OTHER_GROUP = 'a4d7e215-93bc-4f60-8e2a-5c19f07b3d68'
TAG_ENTITY_DUPLICATE = '3f0b7c52-9d1e-4c86-a7f4-61e2d8b05a93'

ERROR_CODES = {
    TAG_TYPE_NOT_FOUND: 'Typ tagu s daným id neexistuje.',
    TAG_TYPE_CONFLICT: 'Typ tagu mezitím změnil někdo jiný (zastaralý lastchange).',
    TAG_TYPE_PARENT_NOT_FOUND: 'Nadřazený typ tagu neexistuje.',
    TAG_TYPE_CYCLE: 'Změna nadřazeného typu by ve stromu typů vytvořila cyklus.',
    TAG_TYPE_HAS_CHILDREN: 'Typ tagu nelze smazat, protože má podřízené typy.',
    TAG_TYPE_HAS_TAGS: 'Typ tagu nelze smazat, protože ho používají tagy.',
    TAG_NOT_FOUND: 'Tag s daným id neexistuje.',
    TAG_CONFLICT: 'Tag mezitím změnil někdo jiný (zastaralý lastchange).',
    TAG_USER_REQUIRED: 'Operace s tagem vyžaduje přihlášeného uživatele.',
    TAG_MEMBERSHIP_UNKNOWN: 'Členství uživatele ve skupinách se nepodařilo ověřit ve službě UG.',
    TAG_NOT_OWNER: 'Touto operací jde změnit jen vlastní osobní tag.',
    TAG_CLEANUP_NOT_USER: 'Úklid jde spustit jen pro uživatele, zadané id patří skupině.',
    TAG_CLEANUP_UNVERIFIED: 'Ve službě UG se nepodařilo ověřit, že zadané id nepatří skupině.',
    TAG_TYPE_REFERENCE_NOT_FOUND: 'Typ přiřazovaný k tagu neexistuje.',
    TAG_HAS_ASSIGNMENTS: 'Tag nelze smazat, protože je přiřazený k entitám.',
    TAG_ENTITY_NOT_FOUND: 'Přiřazení tagu s daným id neexistuje.',
    TAG_ENTITY_CONFLICT: 'Přiřazení tagu mezitím změnil někdo jiný (zastaralý lastchange).',
    TAG_ENTITY_TAG_NOT_FOUND: 'Přiřazovaný tag neexistuje.',
    TAG_ENTITY_INVALID_INPUT: 'Přiřazení tagu musí obsahovat entity_id, entity_type_id a tag_id.',
    TAG_ENTITY_USER_REQUIRED: 'Operace vyžaduje přihlášeného uživatele.',
    TAG_ENTITY_NOT_OWNER: 'Přiřazení tagu může změnit nebo odebrat pouze jeho vlastník.',
    TAG_ENTITY_TYPE_NOT_SUPPORTED: 'Tento druh entity nejde označit tagem.',
    TAG_ENTITY_TARGET_NOT_FOUND: 'Označovaná entita neexistuje nebo ji uživatel nevidí.',
    TAG_ENTITY_TARGET_UNVERIFIED: 'Označovanou entitu se nepodařilo ověřit u služby, které patří.',
    TAG_ENTITY_OTHER_GROUP: 'Člen skupiny smí tag vyměnit jen za tag stejné skupiny nebo Univerzity.',
    TAG_ENTITY_DUPLICATE: 'Vlastník už má k této entitě stejný tag přiřazený.',
}
