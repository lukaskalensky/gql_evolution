"""Oprávnění domény Tags (typy tagů a definice tagů).

TAG_ADMIN_ROLES
    Role oprávněné spravovat číselníky domény Tags. Ověřují se vůči RBAC objektu
    TAG_RBACOBJECT_ID, tj. uživatel musí mít roli na skupině „Univerzita“.
    TODO (doménové rozhodnutí): název role zatím nemá v repozitáři precedens; použita je obecná
    role UOIS „administrátor“. Po potvrzení stačí upravit tento seznam.

TAG_RBACOBJECT_ID
    RBAC objekt, vůči kterému se autorizují všechny změny typů tagů a tagů a ke kterému se vážou
    nově vytvořené záznamy. Číselník nemá patřit konkrétnímu uživateli (např. tomu, kdo záznam
    založil), ale má být sdílený celou organizací, proto je RBAC objektem kořenová skupina
    „Univerzita“ z UG (viz demo data systemdata.hk2026.json, group id d75d64a4-...).

TagRbacProviderExtension
    Poskytuje resolveru `rbacobject_id` = TAG_RBACOBJECT_ID pro insert, update i delete.
    Nebere ho z `db_row`, protože seedované záznamy mají `rbacobject_id` NULL a standardní
    RbacProviderExtension by pak role ověřoval vůči id samotného tagu.
"""

import uuid

import strawberry
from uoishelpers.gqlpermissions.RbacProviderExtension import RbacProviderExtension

TAG_ADMIN_ROLES = ['administrátor']

TAG_RBACOBJECT_ID = uuid.UUID('d75d64a4-bf5f-43c5-9c14-8fda7aff6c09')


class TagRbacProviderExtension(RbacProviderExtension):
    """RbacProviderExtension s pevným RBAC objektem domény Tags (skupina Univerzita)."""

    async def provide_rbac_object_id(self, source, info: strawberry.types.Info, *args, **kwargs):
        return TAG_RBACOBJECT_ID
