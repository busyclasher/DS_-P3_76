"""Shared MongoDB index declarations for normal startup and explicit setup."""
from .history import MOTORCYCLE_SUMMARY_COLLECTION, SUMMARY_COLLECTION
from .monitoring import COLLECTION, ATTEMPTS, JOBS

MONGO_INDEXES = {
    'availability_readings': [
        ([('carpark_id', 1), ('lot_type', 1), ('timestamp', -1)], True),
        ([('carpark_id', 1), ('timestamp', -1)], False),
        ([('location', '2dsphere')], False),
    ],
    SUMMARY_COLLECTION: [([('carpark_id', 1), ('hour_start', 1)], True),
                         ([('carpark_id', 1), ('weekday', 1), ('hour', 1), ('hour_start', 1)], False)],
    MOTORCYCLE_SUMMARY_COLLECTION: [([('carpark_id', 1), ('hour_start', 1)], True),
                                    ([('carpark_id', 1), ('weekday', 1), ('hour', 1), ('hour_start', 1)], False)],
    COLLECTION: [], ATTEMPTS: [], JOBS: [],
}


def ensure_indexes(collection):
    """Preserve equivalent custom index names; conflicting indexes still fail."""
    existing = list(collection.list_indexes())
    for keys, unique in MONGO_INDEXES.get(collection.name, []):
        if any(list(item['key'].items()) == keys and bool(item.get('unique', False)) == unique
               and not any(item.get(option) for option in ('sparse','partialFilterExpression','hidden','collation'))
               and 'expireAfterSeconds' not in item for item in existing):
            continue
        collection.create_index(keys, unique=unique)
