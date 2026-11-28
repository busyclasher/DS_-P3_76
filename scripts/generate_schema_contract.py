"""Generate review artefacts from canonical DDL in an isolated PG16 schema.

Requires DATABASE_URL. Creates/drops only a randomly named temporary schema.
Run as: python -m scripts.generate_schema_contract
"""
import json
import os
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from app import schema


def main():
    """Install the current DDL in a temporary PostgreSQL 16 schema and write the contract and schema.sql."""
    root = Path(__file__).resolve().parents[1]
    namespace = 'schema_contract_' + uuid4().hex
    with psycopg.connect(os.environ['DATABASE_URL']) as conn:
        if conn.info.server_version // 10000 != 16:
            raise RuntimeError('Generate the contract using PostgreSQL 16')
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(namespace)))
        schema.configure(conn, namespace)
        for ddl in schema.DDL:
            conn.execute(ddl)
        contract = {'source_sha256': schema.source_hash(), 'postgres_major': 16,
                    'catalogue': schema.catalogue(conn, namespace)}
        # Roll back the entire fixture, including its sequence/function/indexes.
        conn.rollback()
    schema.CONTRACT.write_text(json.dumps(contract, indent=2) + '\n', encoding='utf-8')
    (root / 'docs' / 'schema.sql').write_text(schema.export_sql(), encoding='utf-8')
    print('Generated app/schema_contract.json and docs/schema.sql from PostgreSQL 16')


if __name__ == '__main__':
    main()
