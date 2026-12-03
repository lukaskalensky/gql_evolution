"""Oprávnění domény Tags (typy tagů a definice tagů).

TAG_ADMIN_ROLES
    Role oprávněné spravovat číselníky domény Tags.
    TODO (doménové rozhodnutí): název role zatím nemá v repozitáři precedens; použita je obecná
    role UOIS „administrátor“. Po potvrzení stačí upravit tento seznam.

TAG_RBACOBJECT_ID
    RBAC objekt, ke kterému se vážou nově vytvořené typy tagů a tagy. Číselník nemá patřit
    konkrétnímu uživateli (např. tomu, kdo záznam založil), ale má být sdílený celou
    organizací, proto je RBAC objektem kořenová skupina „Univerzita“ z UG
    (viz demo data systemdata.hk2026.json, group id d75d64a4-...).
"""

import uuid

TAG_ADMIN_ROLES = ['administrátor']

TAG_RBACOBJECT_ID = uuid.UUID('d75d64a4-bf5f-43c5-9c14-8fda7aff6c09')
