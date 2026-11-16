"""Current-schema setup for verifiers that already own an isolated namespace."""
from app import schema


def install_current_schema(connect):
    """Install the complete target schema, default tariff and migration ledger.

    The caller must create and clean up its own uniquely named PostgreSQL schema.
    Refuse public so this helper cannot accidentally provision application data.
    """
    with connect() as conn:
        namespace = conn.execute('SELECT current_schema()').fetchone()[0]
        if not namespace or namespace == 'public':
            raise ValueError('A dedicated temporary PostgreSQL schema is required')
        schema.configure(conn, namespace)
        schema.install_postgres(conn, schema.load_contract(), namespace)
