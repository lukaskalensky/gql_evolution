import strawberry
from uoishelpers.gqlpermissions import OnlyForAuthentized as _OnlyForAuthentized
from uoishelpers.resolvers import getUserFromInfo


class OnlyForAuthentized(_OnlyForAuthentized):
    """Pustí jen uživatele, kterého UG poznala.

    Nepřihlášenému nastaví WhoAmIExtension prázdného uživatele `{}` a knihovní verze kontroluje
    jen None, takže by ho pustila.
    """

    async def has_permission(self, source, info: strawberry.types.Info, **kwargs) -> bool:
        # Předek zároveň připraví výchozí hodnotu pro on_unauthorized.
        if not await super().has_permission(source, info, **kwargs):
            return False
        return self.isDEMO or bool(getUserFromInfo(info).get('id'))
