import strawberry
from src.common.features import events_enabled
from src.GraphTypeDefinitions.Domain_Tags import Mutation_Domain_Tags

if events_enabled():
    from src.GraphTypeDefinitions.Domain_Events import Mutation_Domain_Events

    @strawberry.type(description='Root mutation')
    class Mutation(Mutation_Domain_Events, Mutation_Domain_Tags):
        pass
else:
    # V nasazeni vlastni eventy gql_office (viz src/common/features.py).
    @strawberry.type(description='Root mutation')
    class Mutation(Mutation_Domain_Tags):
        pass
