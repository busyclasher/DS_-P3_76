"""Regenerate historical catalogue contracts from pinned SQL using PostgreSQL 16.

Run ``python -m app.schema_baselines.generate`` with DATABASE_URL pointing to an
isolated verification server. Only random temporary schemas are created; the
whole fixture transaction is rolled back. Never replace the pinned SQL with
current DDL, or an upgrade test would stop testing the historical database.
"""
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql

from app import schema


def main():
    """Rebuild each historical contract from its pinned SQL in a rolled-back temporary schema."""
    root = Path(__file__).resolve().parent
    manifest_path = root / 'manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    for profile in manifest['profiles']:
        content = (root / profile['sql']).read_bytes()
        if hashlib.sha256(content).hexdigest() != profile['sql_sha256']:
            raise ValueError(f"Pinned SQL hash mismatch: {profile['sql']}")
        # Strip only the exported outer transaction, so even sequences/functions
        # remain inside the temporary schema's rollback-only transaction.
        statements = '\n'.join(line for line in content.decode('utf-8').splitlines()
                               if line not in ('BEGIN;', 'COMMIT;'))
        namespace = 'schema_baseline_' + uuid4().hex
        with psycopg.connect(os.environ['DATABASE_URL']) as conn:
            if conn.info.server_version // 10000 != 16:
                raise RuntimeError('Generate historical contracts using PostgreSQL 16')
            conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(namespace)))
            schema.configure(conn, namespace)
            conn.execute(statements)
            catalogue = schema.catalogue(conn, namespace)
            assert len(catalogue['tables']) == profile['tables']
            contract = {'postgres_major': 16, 'source_sha256': profile['sql_sha256'],
                        'catalogue': catalogue}
            conn.rollback()
        filename = str(Path(profile['sql']).with_suffix('.json'))
        (root / filename).write_text(json.dumps(contract, indent=2) + '\n', encoding='utf-8')
        profile['contract'] = filename
        print(f"Generated {filename}: {len(catalogue['tables'])} historical tables")
    manifest_path.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
