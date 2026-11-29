"""Shared MongoDB index declarations for normal startup and explicit setup."""
from collections.abc import Mapping

from . import forecast_log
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

# Optional collections: explicit setup creates them, but a database without them is still
# ready (the check only warns), so adding one never stops an existing installation starting.
OPTIONAL_MONGO_INDEXES = {forecast_log.COLLECTION: forecast_log.INDEXES}

# Declared from 4 to 8 November 2026 and no longer used: every reading query filters on
# carpark_id and lot_type, which the unique index serves, and no reading has a location
# field. Startup leaves them in place. Explicit setup drops only the recognised
# historical definitions below; custom names and customised options are retained.
RETIRED_INDEXES = {
    'availability_readings': {
        'carpark_id_1_timestamp_-1': {
            'keys': [('carpark_id', 1), ('timestamp', -1)],
            'server_options': {'v': 2},
        },
        'location_2dsphere': {
            'keys': [('location', '2dsphere')],
            'server_options': {'v': 2, '2dsphereIndexVersion': 3},
        },
    },
}


def retired(collection_name, item):
    """Recognise only historical indexes, never arbitrary matching key patterns.

    MongoDB 7's ``list_indexes`` includes ``v: 2`` and, for the default sphere
    index, ``2dsphereIndexVersion: 3``. These server-added fields are part of the
    recognised descriptor, not unexplained custom options. Omitted boolean
    defaults and explicit false are equivalent. Unknown fields/versions, custom
    names, TTL, partial filters and collations are deliberately not normalised
    away: explicit setup must preserve those indexes for review.
    """
    expected = RETIRED_INDEXES.get(collection_name, {}).get(item.get('name'))
    if expected is None or not isinstance(item.get('key'), Mapping):
        return False
    if list(item['key'].items()) != expected['keys']:
        return False
    defaults = {'unique', 'sparse', 'hidden'}
    allowed = {'name', 'key', *defaults, *expected['server_options']}
    if set(item) - allowed:
        return False
    if any(item.get(option, False) is not False for option in defaults):
        return False
    return all(item.get(option) == value for option, value in expected['server_options'].items())


def ensure_indexes(collection):
    """Preserve equivalent custom index names; conflicting indexes still fail."""
    existing = list(collection.list_indexes())
    for keys, unique in (MONGO_INDEXES | OPTIONAL_MONGO_INDEXES).get(collection.name, []):
        if any(list(item['key'].items()) == keys and bool(item.get('unique', False)) == unique
               and not any(item.get(option) for option in ('sparse', 'partialFilterExpression', 'hidden', 'collation'))
               and 'expireAfterSeconds' not in item for item in existing):
            continue
        collection.create_index(keys, unique=unique)


def drop_retired_indexes(collection):
    """Drop only recognised historical definitions; return their exact names."""
    dropped = [item['name'] for item in collection.list_indexes() if retired(collection.name, item)]
    for name in dropped:
        collection.drop_index(name)
    return dropped
