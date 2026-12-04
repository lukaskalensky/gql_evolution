import uuid
import strawberry

IDType = uuid.UUID


@strawberry.federation.type(
    extend=True,
    keys=['id'],
)
class RBACObjectGQLModel:
    """Externi RBAC objekt vlastneny UG subgrafem (stejny stub jako v office/granting/projects)."""

    id: IDType = strawberry.federation.field(external=True)

    @classmethod
    async def resolve_reference(cls, info: strawberry.Info, id: IDType, **kwargs):
        """Externí entita: vrací jen referenci {id}, zbytek dodá vlastnický subgraf přes gateway."""
        return None if id is None else cls(id=id)
