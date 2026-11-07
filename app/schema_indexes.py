"""Shared MongoDB index declarations for normal startup and explicit setup."""
from .history import MOTORCYCLE_SUMMARY_COLLECTION, SUMMARY_COLLECTION
from .monitoring import COLLECTION, ATTEMPTS, JOBS

MONGO_INDEXES = {
    'availability_readings': [
        ([('carpark_id', 1), ('lot_type', 1), ('timestamp', -1)], True),
    ],
    SUMMARY_COLLECTION: [([('carpark_id', 1), ('hour_start', 1)], True),
                         ([('carpark_id', 1), ('weekday', 1), ('hour', 1), ('hour_start', 1)], False)],
    MOTORCYCLE_SUMMARY_COLLECTION: [([('carpark_id', 1), ('hour_start', 1)], True),
                                    ([('carpark_id', 1), ('weekday', 1), ('hour', 1), ('hour_start', 1)], False)],
    COLLECTION: [], ATTEMPTS: [], JOBS: [],
}

# Declared from 4 to 8 November 2026 and no longer used: every reading query filters on
# carpark_id and lot_type, which the unique index serves, and no reading has a location
# field. Startup leaves them in place; `python -m app.schema apply` (or `migrate`) drops them.
RETIRED_INDEXES = {
    'availability_readings': [[('carpark_id', 1), ('timestamp', -1)], [('location', '2dsphere')]],
}


def retired(collection_name, item):
    """True for an existing non-unique index whose keys match a retired declaration."""
    return not item.get('unique') and list(item['key'].items()) in RETIRED_INDEXES.get(collection_name, [])


def ensure_indexes(collection):
    """Preserve equivalent custom index names; conflicting indexes still fail."""
    existing = list(collection.list_indexes())
    for keys, unique in MONGO_INDEXES.get(collection.name, []):
        if any(list(item['key'].items()) == keys and bool(item.get('unique', False)) == unique
               and not any(item.get(option) for option in ('sparse','partialFilterExpression','hidden','collation'))
               and 'expireAfterSeconds' not in item for item in existing):
            continue
        collection.create_index(keys, unique=unique)


def drop_retired_indexes(collection):
    """Drop retired indexes by key, whatever their name; returns the names dropped."""
    dropped = [item['name'] for item in collection.list_indexes() if retired(collection.name, item)]
    for name in dropped:
        collection.drop_index(name)
    return dropped
