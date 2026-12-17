"""Student accounts and sessions in the existing SQLite file. Only scrypt password hashes are stored."""
import hashlib
import hmac
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timezone

from server.domain import ValidationError

COOKIE_NAME = 'keji_session'
SESSION_SECONDS = 7 * 24 * 3600
MAX_ATTEMPTS, WINDOW_SECONDS = 5, 600
EMAIL = re.compile(r'[^@\s]{1,64}@[^@\s.]{1,63}(?:\.[^@\s.]{1,63})+')
SCRYPT = (2 ** 14, 8, 1)


class AuthError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def email_of(body):
    value = body.get('email') if isinstance(body, dict) else None
    if not isinstance(value, str) or len(value) > 254 or not EMAIL.fullmatch(value.strip().lower()):
        raise ValidationError('请填写有效的邮箱地址')
    return value.strip().lower()


def password_of(body):
    value = body.get('password') if isinstance(body, dict) else None
    if not isinstance(value, str) or not 8 <= len(value) <= 128:
        raise ValidationError('密码长度需为 8 至 128 位')
    return value


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    n, r, p = SCRYPT
    digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
    return f'scrypt${n}${r}${p}${salt.hex()}${digest.hex()}'


def verify_password(password, stored):
    try:
        scheme, n, r, p, salt, digest = stored.split('$')
        if (scheme, int(n), int(r), int(p)) != ('scrypt', *SCRYPT):
            return False
        expected = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(expected, bytes.fromhex(digest))
    except (AttributeError, ValueError):
        return False


def digest_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def session_cookie(token, max_age=SESSION_SECONDS):
    return f'{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}'


class Accounts:
    """Users and sessions. Every method opens its own connection, like the other repositories."""

    def __init__(self, repository):
        self.repository = repository
        with closing(repository.connect()) as db, db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL, created_at TEXT NOT NULL, expires_at INTEGER NOT NULL);
            ''')
        self.lock = threading.Lock()
        self.failures, self.connector_keys = {}, {}
        # Verifying against a throwaway hash keeps unknown and known emails equally slow.
        self.dummy = hash_password(secrets.token_urlsafe(16))

    def register(self, body):
        email, password = email_of(body), password_of(body)
        user = {'id': secrets.token_hex(12), 'email': email}
        try:
            with closing(self.repository.connect()) as db, db:
                db.execute('INSERT INTO users VALUES (?,?,?,?)', (user['id'], email, hash_password(password),
                           datetime.now(timezone.utc).isoformat(timespec='seconds')))
        except sqlite3.IntegrityError:
            raise AuthError(409, '该邮箱已注册，请直接登录') from None
        return user

    def login(self, body):
        email = email_of(body)
        password = body.get('password') if isinstance(body, dict) else None
        if not isinstance(password, str) or len(password) > 128:
            raise AuthError(401, '邮箱或密码不正确')
        if self._throttled(email):
            raise AuthError(429, '登录尝试过多，请十分钟后再试')
        with closing(self.repository.connect()) as db:
            row = db.execute('SELECT id, email, password_hash FROM users WHERE email=?', (email,)).fetchone()
        if not verify_password(password, row['password_hash'] if row else self.dummy):
            self._record_failure(email)
            raise AuthError(401, '邮箱或密码不正确')
        with self.lock:
            self.failures.pop(email, None)
        return {'id': row['id'], 'email': row['email']}, self.create_session(row['id'])

    def create_session(self, user_id, seconds=SESSION_SECONDS):
        token, now = secrets.token_urlsafe(32), time.time()
        with closing(self.repository.connect()) as db, db:
            db.execute('DELETE FROM sessions WHERE expires_at <= ?', (int(now),))
            db.execute('INSERT INTO sessions VALUES (?,?,?,?)', (digest_token(token), user_id,
                       datetime.now(timezone.utc).isoformat(timespec='seconds'), int(now + seconds)))
        return token

    def user_for_token(self, token):
        if not token or len(token) > 128:
            return None
        with closing(self.repository.connect()) as db, db:
            row = db.execute('SELECT users.id, users.email, sessions.expires_at FROM sessions '
                             'JOIN users ON users.id = sessions.user_id WHERE token_hash=?', (digest_token(token),)).fetchone()
            if row and row['expires_at'] <= time.time():
                db.execute('DELETE FROM sessions WHERE token_hash=?', (digest_token(token),))
                row = None
        return {'id': row['id'], 'email': row['email']} if row else None

    def logout(self, token):
        user = self.user_for_token(token)
        if user:
            with closing(self.repository.connect()) as db, db:
                db.execute('DELETE FROM sessions WHERE token_hash=?', (digest_token(token),))
            self.drop_connector_keys(user['id'])
        return user

    def connector_key(self, user_id):
        with self.lock:
            for key, owner in self.connector_keys.items():
                if owner == user_id:
                    return key
            key = secrets.token_hex(16)
            self.connector_keys[key] = user_id
            return key

    def user_for_connector(self, key):
        with self.lock:
            user_id = self.connector_keys.get(key)
        if not user_id:
            return None
        with closing(self.repository.connect()) as db:
            row = db.execute('SELECT id, email FROM users WHERE id=?', (user_id,)).fetchone()
        return {'id': row['id'], 'email': row['email']} if row else None

    def drop_connector_keys(self, user_id):
        with self.lock:
            self.connector_keys = {key: owner for key, owner in self.connector_keys.items() if owner != user_id}

    def _throttled(self, email):
        with self.lock:
            recent = [at for at in self.failures.get(email, []) if at > time.time() - WINDOW_SECONDS]
            self.failures[email] = recent
            return len(recent) >= MAX_ATTEMPTS

    def _record_failure(self, email):
        with self.lock:
            if len(self.failures) > 1000:
                cutoff = time.time() - WINDOW_SECONDS
                self.failures = {key: [at for at in value if at > cutoff] for key, value in self.failures.items()}
                self.failures = {key: value for key, value in self.failures.items() if value}
            self.failures.setdefault(email, []).append(time.time())
