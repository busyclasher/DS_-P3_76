"""Conservative retirement of the two historical MongoDB reading indexes."""
from copy import deepcopy
from unittest.mock import Mock

import pytest

from app.schema_indexes import drop_retired_indexes, retired


# MongoDB 7 list_indexes descriptors for the old create_index(..., unique=False)
# declarations. It adds v=2 and the default sphere format version=3, while false
# unique/sparse/hidden defaults may be omitted. The integration test verifies
# these fixtures against the supported server rather than inventing metadata.
HISTORICAL = [
    {'v': 2, 'key': {'carpark_id': 1, 'timestamp': -1}, 'name': 'carpark_id_1_timestamp_-1'},
    {'v': 2, 'key': {'location': '2dsphere'}, 'name': 'location_2dsphere', '2dsphereIndexVersion': 3},
]


@pytest.mark.parametrize('descriptor', HISTORICAL)
def test_recognises_only_the_historical_collection_and_effective_defaults(descriptor):
    assert retired('availability_readings', descriptor)
    assert retired('availability_readings', descriptor | {'unique': False, 'sparse': False, 'hidden': False})
    assert not retired('hourly_summaries', descriptor)
    assert not retired('availability_readings', descriptor | {'name': 'team_custom'})


@pytest.mark.parametrize('descriptor', HISTORICAL)
@pytest.mark.parametrize('change', [
    {'unique': True}, {'sparse': True}, {'hidden': True},
    {'partialFilterExpression': {'source': 'ura'}}, {'partialFilterExpression': {}},
    {'collation': {'locale': 'en', 'strength': 2}}, {'collation': {'locale': 'simple'}},
    {'expireAfterSeconds': 0}, {'expireAfterSeconds': 7776000},
    {'v': 1}, {'v': 3}, {'background': True}, {'futureServerOption': False},
])
def test_preserves_custom_or_unrecognised_options(descriptor, change):
    assert not retired('availability_readings', descriptor | change)


def test_key_order_and_server_versions_are_not_guessed():
    history, sphere = HISTORICAL
    assert not retired('availability_readings', history | {'key': {'timestamp': -1, 'carpark_id': 1}})
    assert not retired('availability_readings', history | {'key': {'carpark_id': 1, 'timestamp': 1}})
    assert not retired('availability_readings', history | {'key': [('carpark_id', 1), ('timestamp', -1)]})
    assert not retired('availability_readings', {k: v for k, v in history.items() if k != 'v'})
    assert not retired('availability_readings', {k: v for k, v in sphere.items() if k != '2dsphereIndexVersion'})
    assert not retired('availability_readings', sphere | {'2dsphereIndexVersion': 2})
    assert not retired('availability_readings', sphere | {'2dsphereIndexVersion': 4})
    assert not retired('availability_readings', history | {'2dsphereIndexVersion': 3})


def test_drop_preserves_custom_and_ttl_indexes_and_does_not_mutate_descriptors():
    history, sphere = deepcopy(HISTORICAL)
    descriptors = [history, sphere,
                   history | {'name': 'team_custom'},
                   history | {'name': 'partial_history', 'partialFilterExpression': {'source': 'ura'}},
                   history | {'expireAfterSeconds': 7776000}]
    before = deepcopy(descriptors)
    collection = Mock()
    collection.name = 'availability_readings'
    collection.list_indexes.return_value = descriptors
    assert drop_retired_indexes(collection) == [history['name'], sphere['name']]
    assert [call.args[0] for call in collection.drop_index.call_args_list] == [history['name'], sphere['name']]
    assert descriptors == before
