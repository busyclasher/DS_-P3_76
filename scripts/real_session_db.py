"""Test-only account and session changes for the real-session browser suite.

Used by tests/browser/real_session.e2e.cjs to promote, demote, expire or revoke the
suite's own accounts on a disposable database. It refuses to run unless
PARKSMART_E2E=1 is set, and it only ever touches accounts whose username starts
with "e2e_", so it cannot change a real user even if pointed at the wrong database.

  PARKSMART_E2E=1 DATABASE_URL=... python -m scripts.real_session_db promote e2e_admin_x
"""
import os
import sys

import psycopg

# Each statement takes the list of usernames and only matches e2e_ accounts.
OWN = "left(u.username, 4) = 'e2e_' AND u.username = ANY(%s)"
OPERATIONS = {
    "promote": f"UPDATE app_user u SET role='admin' WHERE {OWN}",
    "demote": f"UPDATE app_user u SET role='user' WHERE {OWN}",
    "expire": "UPDATE auth_session s SET expires_at = now() - interval '1 second' "
              f"FROM app_user u WHERE s.user_id = u.id AND {OWN}",
    "revoke": f"DELETE FROM auth_session s USING app_user u WHERE s.user_id = u.id AND {OWN}",
}


def main(argv):
    """Apply one test-only change to e2e_ accounts, refusing to run outside the end-to-end setup."""
    if os.environ.get("PARKSMART_E2E") != "1":
        sys.exit("refusing to run: set PARKSMART_E2E=1 and point DATABASE_URL at a disposable database")
    if len(argv) < 2 or argv[0] not in OPERATIONS:
        sys.exit(f"usage: python -m scripts.real_session_db {{{','.join(OPERATIONS)}}} e2e_username ...")
    names = argv[1:]
    if any(not name.startswith("e2e_") for name in names):
        sys.exit("refusing to run: every username must start with e2e_")
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        changed = conn.execute(OPERATIONS[argv[0]], (names,)).rowcount
    print(f"{argv[0]}: {changed} row(s)")


if __name__ == "__main__":
    main(sys.argv[1:])
