"""Read-only administrator workspace capabilities; no setup or role mutations."""
from datetime import datetime, timezone

TABLES = ('carpark', 'operator', 'rate_schedule', 'carpark_management', 'admin_event')


def overview(connect, user):
    """Describe the administrator workspace: which modules are set up, and whether they can be edited."""
    with connect() as conn:
        conn.execute('SET LOCAL statement_timeout = 5000')
        ready = dict(zip(TABLES, conn.execute(
            'SELECT ' + ','.join('to_regclass(%s) IS NOT NULL' for _ in TABLES), TABLES).fetchone()))
    reference = all(ready[key] for key in ('carpark', 'operator', 'rate_schedule'))
    parks = reference and ready['carpark_management']
    rates = ready['carpark'] and ready['rate_schedule']
    audit = ready['admin_event']

    def module(ident, title, description, available, editable=False):
        """One workspace card with its availability note."""
        note = 'Ready to open.' if available else 'Setup required. Ask the operator to complete this feature’s setup.'
        if available and ident in ('carparks', 'tariffs') and not editable:
            note = 'Available to view. Change-history setup is required before edits can be saved.'
        return {'id': ident, 'title': title, 'description': description, 'available': bool(available),
                'can_edit': bool(editable), 'note': note}
    return {'checked_at': datetime.now(timezone.utc),
            'user': {key: user[key] for key in ('id', 'username', 'display_name', 'role')},
            'modules': [
                module('carparks', 'Car parks', 'Maintain car-park details, tariff assignments and active status.', parks, parks and audit),
                module('tariffs', 'Tariffs', 'Maintain rates, verification details and archived schedules.', rates, rates and audit),
                module('monitoring', 'Data monitoring', 'Review database and live collector status.', True),
                module('history', 'Change history', 'Review administrator actions and before/after values.', audit),
            ]}
