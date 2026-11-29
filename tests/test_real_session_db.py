"""The real-session helper must never touch an account outside the browser suite's own."""
import os
import subprocess
import sys

import pytest


def run(*args, e2e='1'):
    """Run the helper script with the opt-in variable set (or unset) and return the result."""
    env = {k: v for k, v in os.environ.items() if k != 'PARKSMART_E2E'}
    if e2e is not None:
        env['PARKSMART_E2E'] = e2e
    env['DATABASE_URL'] = 'postgresql://nobody@127.0.0.1:1/never'   # unreachable: guards must stop first
    return subprocess.run([sys.executable, '-m', 'scripts.real_session_db', *args],
                          capture_output=True, text=True, env=env)


@pytest.mark.parametrize('e2e', [None, '0', 'yes'])
def test_refuses_without_the_explicit_opt_in(e2e):
    result = run('demote', 'e2e_admin_x', e2e=e2e)
    assert result.returncode != 0
    assert 'PARKSMART_E2E=1' in result.stderr


def test_refuses_any_account_outside_the_suite():
    result = run('demote', 'e2e_admin_x', 'real_admin')
    assert result.returncode != 0
    assert 'must start with e2e_' in result.stderr


def test_refuses_unknown_operations():
    result = run('drop', 'e2e_admin_x')
    assert result.returncode != 0
    assert 'usage' in result.stderr


def test_every_statement_is_limited_to_suite_accounts():
    from scripts.real_session_db import OPERATIONS, OWN
    assert "left(u.username, 4) = 'e2e_'" in OWN
    assert all(OWN in statement for statement in OPERATIONS.values())
