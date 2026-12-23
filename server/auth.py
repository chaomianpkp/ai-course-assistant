"""Student accounts and sessions in the existing SQLite file. Only scrypt password hashes are stored."""
import base64
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timezone

from server.domain import ValidationError
from server.repository import account_data_summary, delete_account_data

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
                CREATE TABLE IF NOT EXISTS teaching_logins (
                    user_id TEXT PRIMARY KEY, key_id TEXT NOT NULL, sealed BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS temporary_passwords (
                    user_id TEXT PRIMARY KEY, expires_at INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS account_events (
                    actor_id TEXT NOT NULL, target_id TEXT NOT NULL, action TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS orphaned_accounts (
                    user_id TEXT PRIMARY KEY, email TEXT NOT NULL, deleted_at TEXT NOT NULL, deleted_by TEXT NOT NULL);
            ''')
            # Only a previously verified account may be promoted. Never trust a registration email alone.
            admin = db.execute('SELECT id FROM users WHERE id=? AND email=? AND id NOT IN '
                               '(SELECT user_id FROM temporary_passwords)',
                               (os.getenv('KEJI_ADMIN_ID', '').strip(),
                                os.getenv('KEJI_ADMIN_EMAIL', '').strip().lower())).fetchone()
            self.admin_id = admin['id'] if admin else None
            if admin:
                db.execute('DELETE FROM sessions WHERE user_id=?', (self.admin_id,))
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
            row = db.execute('SELECT id, email, password_hash, expires_at FROM users '
                             'LEFT JOIN temporary_passwords ON user_id=id WHERE email=?', (email,)).fetchone()
        if not verify_password(password, row['password_hash'] if row else self.dummy):
            self._record_failure(email)
            raise AuthError(401, '邮箱或密码不正确')
        replacement = None
        if row['expires_at'] is not None:
            if row['expires_at'] <= time.time():
                raise AuthError(401, '临时密码已过期，请联系管理员')
            if 'newPassword' not in body:
                raise AuthError(428, '请先设置新密码')
            new_password = password_of({'password': body['newPassword']})
            if new_password == password:
                raise ValidationError('新密码不能与临时密码相同')
            replacement = hash_password(new_password)
        with closing(self.repository.connect()) as db, db:
            # A concurrent reset, rename or deletion must not resurrect the old session.
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM users WHERE id=? AND email=? AND password_hash=?',
                              (row['id'], email, row['password_hash'])).fetchone():
                raise AuthError(401, '账号已变更，请重新登录')
            if replacement:
                db.execute('UPDATE users SET password_hash=? WHERE id=?', (replacement, row['id']))
                db.execute('DELETE FROM temporary_passwords WHERE user_id=?', (row['id'],))
            token = self._issue_session(db, row['id'], SESSION_SECONDS)
        with self.lock:
            self.failures.pop(email, None)
        return self._identity(row), token

    def _identity(self, row):
        user = {'id': row['id'], 'email': row['email']}
        if row['id'] == self.admin_id:
            user['isAdmin'] = True
        return user

    def create_session(self, user_id, seconds=SESSION_SECONDS):
        with closing(self.repository.connect()) as db, db:
            return self._issue_session(db, user_id, seconds)

    @staticmethod
    def _issue_session(db, user_id, seconds):
        token, now = secrets.token_urlsafe(32), time.time()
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
        return self._identity(row) if row else None

    def logout(self, token):
        user = self.user_for_token(token)
        if user:
            with closing(self.repository.connect()) as db, db:
                db.execute('DELETE FROM sessions WHERE token_hash=?', (digest_token(token),))
            self.drop_connector_keys(user['id'])
        return user

    def teaching_login(self, token, body):
        """Keep only the browser-sealed envelope. Recheck the session inside the transaction."""
        if not isinstance(body, dict):
            raise ValidationError('教学网登录设置格式无效')
        action = body.get('action')
        fields = {'userId', 'action'}
        if action in ('save', 'clear', 'open'):
            fields.add('revision')
        if action == 'save':
            fields.update(('keyId', 'sealed'))
        if action not in ('status', 'save', 'clear', 'open') or set(body) != fields:
            raise ValidationError('仅接受加密的教学网登录设置')
        with closing(self.repository.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE' if action in ('save', 'clear') else 'BEGIN')
            session = db.execute('SELECT user_id FROM sessions WHERE token_hash=? AND expires_at>?',
                                 (digest_token(token), time.time())).fetchone()
            if not session or session['user_id'] != body['userId'] or session['user_id'] == self.admin_id:
                raise AuthError(403, '课迹账号已变化，请刷新页面')
            user = session['user_id']
            row = db.execute('SELECT key_id, sealed FROM teaching_logins WHERE user_id=?', (user,)).fetchone()
            revision = row['key_id'] if row else ''
            if action != 'status' and body['revision'] != revision:
                raise AuthError(409, '登录设置已变化，请重新打开设置')
            if action == 'open':
                if not row:
                    raise AuthError(409, '请先配置教学网账号')
                return {'sealed': base64.b64encode(row['sealed']).decode('ascii')}
            if action == 'save':
                key_id = body['keyId']
                if not isinstance(key_id, str) or not re.fullmatch('[0-9a-f]{32}', key_id) or key_id == revision:
                    raise ValidationError('请重新保存登录设置')
                try:
                    sealed = base64.b64decode(body['sealed'], validate=True)
                except (ValueError, TypeError):
                    raise ValidationError('登录密文无效') from None
                if not 48 <= len(sealed) <= 2048:
                    raise ValidationError('登录密文长度无效')
                db.execute('INSERT OR REPLACE INTO teaching_logins VALUES (?,?,?)', (user, key_id, sealed))
                revision = key_id
            elif action == 'clear':
                db.execute('DELETE FROM teaching_logins WHERE user_id=?', (user,))
                revision = ''
            return {'revision': revision}

    def students(self):
        with closing(self.repository.connect()) as db:
            rows = db.execute('SELECT id, email, created_at AS createdAt FROM users '
                              'WHERE id != ? ORDER BY created_at DESC, email', (self.admin_id,))
            return [dict(row) for row in rows]

    def manage_student(self, target, action, body):
        if target == self.admin_id:
            raise AuthError(403, '不能修改管理员账号')
        if not isinstance(body, dict):
            raise ValidationError('请提交账号信息')
        if action == 'reset':
            temporary = hash_password(password_of(body))
        elif action == 'email':
            new_email = email_of(body)
        elif action == 'delete':
            if body.get('data', 'keep') not in ('keep', 'delete'):
                raise ValidationError('请选择保留或一并删除该学生的课程数据')
        else:
            raise AuthError(404, '操作不存在')
        with closing(self.repository.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT email FROM users WHERE id=?', (target,)).fetchone()
            if not row:
                raise AuthError(404, '学生账号不存在')
            if row['email'] != body.get('currentEmail'):
                raise AuthError(409, '邮箱不匹配，请刷新列表后重试')
            if action == 'email':
                if new_email == row['email']:
                    raise ValidationError('请输入不同的邮箱')
                try:
                    db.execute('UPDATE users SET email=? WHERE id=?', (new_email, target))
                except sqlite3.IntegrityError:
                    raise AuthError(409, '该邮箱已被使用') from None
            elif action == 'reset':
                db.execute('UPDATE users SET password_hash=? WHERE id=?', (temporary, target))
                db.execute('INSERT OR REPLACE INTO temporary_passwords VALUES (?,?)',
                           (target, int(time.time()) + 1800))
            else:
                db.execute('DELETE FROM temporary_passwords WHERE user_id=?', (target,))
                db.execute('DELETE FROM users WHERE id=?', (target,))
                # The account is gone: its data is deleted now, or kept as ownerless data the admin can purge later.
                if body.get('data') == 'delete':
                    delete_account_data(db, target)
                    action = 'delete-data'
                elif any(account_data_summary(db, target).values()):
                    db.execute('INSERT OR REPLACE INTO orphaned_accounts VALUES (?,?,?,?)',
                               (target, row['email'], datetime.now(timezone.utc).isoformat(timespec='seconds'),
                                self.admin_id))
            # A replacement login must never inherit the previous student's campus credentials.
            db.execute('DELETE FROM teaching_logins WHERE user_id=?', (target,))
            db.execute('DELETE FROM sessions WHERE user_id=?', (target,))
            db.execute('INSERT INTO account_events VALUES (?,?,?,?)',
                       (self.admin_id, target, action, datetime.now(timezone.utc).isoformat(timespec='seconds')))
        self.drop_connector_keys(target)
        with self.lock:
            self.failures.pop(row['email'], None)
            if action == 'email':
                self.failures.pop(new_email, None)
        return {'ok': True, 'dataDeleted': action == 'delete-data'}

    def orphans(self):
        """Ownerless data left by deleted accounts, with what each former account still owns."""
        with closing(self.repository.connect()) as db:
            rows = db.execute('SELECT * FROM orphaned_accounts ORDER BY deleted_at DESC, user_id').fetchall()
            return [dict(userId=row['user_id'], email=row['email'], deletedAt=row['deleted_at'],
                        deletedBy=row['deleted_by'], data=account_data_summary(db, row['user_id'])) for row in rows]

    def delete_orphan(self, user_id):
        """Delete one former account's data and forget it. The account itself is already gone."""
        with closing(self.repository.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM orphaned_accounts WHERE user_id=?', (user_id,)).fetchone():
                raise AuthError(404, '无主数据不存在或已删除')
            delete_account_data(db, user_id)
            db.execute('DELETE FROM orphaned_accounts WHERE user_id=?', (user_id,))
            db.execute('INSERT INTO account_events VALUES (?,?,?,?)',
                       (self.admin_id, user_id, 'purge', datetime.now(timezone.utc).isoformat(timespec='seconds')))
        return {'ok': True, 'dataDeleted': True}

    def connector_key(self, token):
        with self.lock:
            # Recheck under the same lock used to revoke keys on reset and logout.
            user = self.user_for_token(token)
            if not user or user.get('isAdmin'):
                raise AuthError(401, '请先登录')
            user_id = user['id']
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
