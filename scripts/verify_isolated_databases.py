"""Run existing integration checks against explicitly selected test services.

Never starts services or installs application schemas. Existing test fixtures and
smoke scripts create and clean only their own uniquely named schemas/databases.
"""
import os
from pathlib import Path
import subprocess
import sys

import psycopg
from pymongo import MongoClient


def main():
    """Run the database tests and smoke scripts against the test services named in the environment."""
    pg = os.environ.get('PARKSMART_SCHEMA_TEST_PG_URL')
    mongo = os.environ.get('PARKSMART_SCHEMA_TEST_MONGO_URL')
    if not pg or not mongo:
        print('Set PARKSMART_SCHEMA_TEST_PG_URL and PARKSMART_SCHEMA_TEST_MONGO_URL '
              'to isolated PostgreSQL 16 and MongoDB 7 test services.', file=sys.stderr)
        return 2
    try:
        with psycopg.connect(pg, connect_timeout=5) as conn:
            if conn.info.server_version // 10000 != 16:
                print('PostgreSQL 16 is required.', file=sys.stderr)
                return 2
        with MongoClient(mongo, serverSelectionTimeoutMS=5000, connectTimeoutMS=5000) as client:
            if not client.server_info()['version'].startswith('7.'):
                print('MongoDB 7 is required.', file=sys.stderr)
                return 2
    except Exception as error:
        # Connection errors may contain credential-bearing connection details.
        print(f'Test database preflight failed ({type(error).__name__}); '
              'check the local service configuration.', file=sys.stderr)
        return 2
    root = Path(__file__).resolve().parents[1]
    environment = {**os.environ, 'DATABASE_URL': pg}
    checks = [('pytest', '-q')]
    checks += [(f'scripts.verify_{name}',) for name in (
        'locations', 'plans', 'account_deletion', 'admin_workspace', 'carparks', 'tariffs', 'audit')]
    for module, *arguments in checks:
        print(f'Running {module}', flush=True)
        result = subprocess.run([sys.executable, '-m', module, *arguments], cwd=root, env=environment)
        if result.returncode:
            return result.returncode
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
