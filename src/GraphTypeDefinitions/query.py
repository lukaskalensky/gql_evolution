import strawberry
from src.common.features import events_enabled
from src.GraphTypeDefinitions.Domain_Tags import Query_Domain_Tags

if events_enabled():
    from src.GraphTypeDefinitions.Domain_Events import Query_Domain_Events

    @strawberry.type(description='Root query')
    class Query(Query_Domain_Events, Query_Domain_Tags):
        pass
else:
    # V nasazeni vlastni eventy gql_office (viz src/common/features.py).
    @strawberry.type(description='Root query')
    class Query(Query_Domain_Tags):
        pass
