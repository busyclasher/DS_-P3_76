"""Local PostgreSQL accounts. Raw session tokens and passwords are never stored."""
import base64
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from psycopg.errors import UniqueViolation

ACCOUNT_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_user (
 id UUID PRIMARY KEY, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
 display_name TEXT NOT NULL CHECK (length(display_name) BETWEEN 1 AND 60),
 role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 failed_logins INTEGER NOT NULL DEFAULT 0, locked_until TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS auth_session (
 token_hash BYTEA PRIMARY KEY, csrf_hash BYTEA NOT NULL,
 user_id UUID NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(), expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS auth_session_user ON auth_session(user_id);
"""

SESSION_SECONDS = 12 * 3600
USERNAME = re.compile(r"^[a-z0-9_]{3,32}$")
_DUMMY_HASH = None


def normalize_username(value):
    """Lower-case and trim a username, rejecting anything but 3 to 32 letters, digits or underscores."""
    value = value.strip().lower()
    if not USERNAME.fullmatch(value):
        raise ValueError("Username must be 3–32 letters, digits or underscores")
    return value


def validate_password(value):
    """Reject passwords outside 12 to 128 characters (and over 512 bytes of UTF-8)."""
    if not 12 <= len(value) <= 128 or len(value.encode("utf-8")) > 512:
        raise ValueError("Password must be 12–128 characters")
    return value


def hash_password(value):
    """Hash a password with scrypt and a random salt, in a self-describing encoded form."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(value.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return "scrypt$16384$8$1$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(value, encoded):
    """Check a password against its encoded scrypt hash in constant time."""
    try:
        algorithm, n, r, p, salt, expected = encoded.split("$")
        if (algorithm, n, r, p) != ("scrypt", "16384", "8", "1"):
            return False
        actual = hashlib.scrypt(value.encode("utf-8"), salt=base64.b64decode(salt), n=16384, r=8, p=1, dklen=32)
        return hmac.compare_digest(actual, base64.b64decode(expected))
    except (ValueError, TypeError):
        return False


def _dummy_verify(value):
    """Spend the same scrypt work on a failed lookup so timing does not reveal which usernames exist."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("unregistered-placeholder")
    verify_password(value, _DUMMY_HASH)


def token_digest(token):
    """SHA-256 of a session or CSRF token; only the digest is stored."""
    return hashlib.sha256(token.encode("utf-8")).digest()


def _new_session(conn, user_id):
    """Create a session for the user and return its raw session and CSRF tokens."""
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(seconds=SESSION_SECONDS)
    # Passive cleanup of expired sessions prevents index and table bloat
    conn.execute("DELETE FROM auth_session WHERE expires_at < now()")
    conn.execute(
        "INSERT INTO auth_session (token_hash,csrf_hash,user_id,expires_at) VALUES (%s,%s,%s,%s)",
        (token_digest(token), token_digest(csrf), user_id, expires),
    )
    return token, csrf


def public_user(row):
    """The user fields that are safe to send to the browser."""
    return {"id": str(row[0]), "username": row[1], "display_name": row[2], "role": row[3]}


def register(connect, username, password, display_name):
    """Create an ordinary user and a first session; raises ValueError for bad input or a taken username."""
    username = normalize_username(username)
    validate_password(password)
    display_name = display_name.strip()
    if not 1 <= len(display_name) <= 60:
        raise ValueError("Display name must be 1–60 characters")
    user_id = uuid4()
    encoded = hash_password(password)
    try:
        with connect() as conn:
            conn.execute(
                "INSERT INTO app_user (id,username,password_hash,display_name) VALUES (%s,%s,%s,%s)",
                (user_id, username, encoded, display_name),
            )
            token, csrf = _new_session(conn, user_id)
    except UniqueViolation as exc:
        raise ValueError("Username is already taken") from exc
    return {"id": str(user_id), "username": username, "display_name": display_name, "role": "user"}, token, csrf


def login(connect, username, password):
    """Check the credentials and start a session, or return None.

    Five failed attempts lock the account for 15 minutes. Unknown and locked accounts still run a
    dummy password check so the response time is the same.
    """
    try:
        username = normalize_username(username)
    except ValueError:
        username = ""
    with connect() as conn:
        row = conn.execute(
            "SELECT id,username,display_name,role,password_hash,failed_logins,locked_until "
            "FROM app_user WHERE username=%s FOR UPDATE",
            (username,),
        ).fetchone()
        if row is None:
            _dummy_verify(password)
            return None
        now = datetime.now(timezone.utc)
        if row[6] is not None and row[6] > now:
            _dummy_verify(password)
            return None
        if not verify_password(password, row[4]):
            failures = row[5] + 1
            locked = now + timedelta(minutes=15) if failures >= 5 else None
            conn.execute(
                "UPDATE app_user SET failed_logins=%s,locked_until=%s WHERE id=%s",
                (failures if locked is None else 0, locked, row[0]),
            )
            return None
        conn.execute("UPDATE app_user SET failed_logins=0,locked_until=NULL WHERE id=%s", (row[0],))
        token, csrf = _new_session(conn, row[0])
    return public_user(row), token, csrf


def current_user(connect, token):
    """Return the user behind an unexpired session token, or None."""
    if not token:
        return None
    with connect() as conn:
        row = conn.execute(
            "SELECT u.id,u.username,u.display_name,u.role FROM auth_session s "
            "JOIN app_user u ON u.id=s.user_id "
            "WHERE s.token_hash=%s AND s.expires_at>now()",
            (token_digest(token),),
        ).fetchone()
    return public_user(row) if row else None


def valid_csrf(connect, token, csrf):
    """Whether the CSRF token belongs to the unexpired session."""
    if not token or not csrf:
        return False
    with connect() as conn:
        row = conn.execute(
            "SELECT csrf_hash FROM auth_session WHERE token_hash=%s AND expires_at>now()",
            (token_digest(token),),
        ).fetchone()
    return bool(row and hmac.compare_digest(bytes(row[0]), token_digest(csrf)))


def logout(connect, token):
    """Delete the session."""
    with connect() as conn:
        conn.execute("DELETE FROM auth_session WHERE token_hash=%s", (token_digest(token),))


def update_profile(connect, user_id, display_name):
    """Change the user's display name and return the updated profile."""
    display_name = display_name.strip()
    if not 1 <= len(display_name) <= 60:
        raise ValueError("Display name must be 1–60 characters")
    with connect() as conn:
        row = conn.execute(
            "UPDATE app_user SET display_name=%s,updated_at=now() WHERE id=%s "
            "RETURNING id,username,display_name,role",
            (display_name, user_id),
        ).fetchone()
    return public_user(row) if row else None


def delete_account(connect, user_id, token, csrf, password, confirmation):
    """Delete only the session owner; dependent records cascade in this transaction."""
    if not token or not csrf:
        return "unauthenticated"
    with connect() as conn:
        row = conn.execute(
            "SELECT id,username,password_hash,failed_logins,locked_until FROM app_user WHERE id=%s FOR UPDATE",
            (user_id,),
        ).fetchone()
        if row is None:
            return "unauthenticated"
        session = conn.execute(
            "SELECT csrf_hash FROM auth_session WHERE token_hash=%s AND user_id=%s AND expires_at>now()",
            (token_digest(token), user_id),
        ).fetchone()
        if not session or not hmac.compare_digest(bytes(session[0]), token_digest(csrf)):
            return "unauthenticated"
        if confirmation != row[1]:
            return "confirmation_mismatch"
        now = datetime.now(timezone.utc)
        if row[4] is not None and row[4] > now:
            _dummy_verify(password)
            return "invalid_credentials"
        if not verify_password(password, row[2]):
            failures = row[3] + 1
            locked = now + timedelta(minutes=15) if failures >= 5 else None
            conn.execute(
                "UPDATE app_user SET failed_logins=%s,locked_until=%s WHERE id=%s",
                (failures if locked is None else 0, locked, user_id),
            )
            return "invalid_credentials"
        conn.execute("DELETE FROM app_user WHERE id=%s", (user_id,))
    return "deleted"


def install_schema(connect):
    """Explicit additive account schema installation after operator backup."""
    with connect() as conn:
        conn.execute(ACCOUNT_SCHEMA)


if __name__ == "__main__":
    import os
    import psycopg

    url = os.environ.get("DATABASE_URL", "postgresql://parksmart:local-dev-only@localhost:5432/parksmart")
    install_schema(lambda: psycopg.connect(url, connect_timeout=5))
    print("Account tables are ready")
