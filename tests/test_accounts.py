import base64
import json
import secrets
from unittest.mock import patch
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from server.app import handler_for
from server.auth import Accounts, AuthError, hash_password, verify_password
from server.domain import ValidationError
from server.repository import ACCOUNT_TABLES, CourseRepository
from support import PASSWORD, login

SOURCE = {'title': '课程作业页', 'url': 'https://course.pku.edu.cn/coursework', 'locator': '第二次作业'}
BUNDLE = {'course': {'id': 'se', 'name': '软件工程'},
          'materials': [{'title': '第二次作业', 'category': '作业要求', 'content': '完成OOA分析与设计', 'source': SOURCE}],
          'deadlines': [{'title': '第二次作业', 'due': '2026-11-24T23:59:00+08:00', 'source': SOURCE}]}
COLLECTION = {'course': {'id': 'pku_1_1', 'name': '测试'}, 'materials': [],
              'collection': {'provider': 'pku-blackboard', 'courseKey': '_1_1', 'checkedAt': '2026-11-11T00:00:00Z',
                             'sections': {name: {'count': 0, 'url': 'https://course.pku.edu.cn/content?course_id=_1_1'}
                                          for name in ['notices', 'assignments', 'courseware']}}}


class PasswordTests(unittest.TestCase):
    def test_hash_is_salted_and_only_accepts_the_current_scheme(self):
        first, second = hash_password(PASSWORD), hash_password(PASSWORD)
        self.assertNotEqual(first, second)
        self.assertTrue(verify_password(PASSWORD, first))
        self.assertFalse(verify_password(PASSWORD + 'x', first))
        self.assertFalse(verify_password(PASSWORD, 'scrypt$16384$8$1$00$00'))
        self.assertFalse(verify_password(PASSWORD, 'pbkdf2$16384$8$1$00$00'))
        self.assertFalse(verify_password(PASSWORD, None))


class AccountStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.accounts = Accounts(CourseRepository(Path(self.temp.name) / 'test.sqlite3'))

    def test_register_login_session_and_logout(self):
        user = self.accounts.register({'email': ' Student@Example.edu ', 'password': PASSWORD})
        self.assertEqual(user['email'], 'student@example.edu')
        self.assertEqual(set(user), {'id', 'email'})
        with self.assertRaises(AuthError) as duplicate:
            self.accounts.register({'email': 'student@EXAMPLE.edu', 'password': PASSWORD})
        self.assertEqual(duplicate.exception.status, 409)
        for body in [{'email': 'student@example.edu', 'password': 'wrong-password'},
                     {'email': 'student@example.edu', 'password': 12345678},
                     {'email': 'nobody@example.edu', 'password': PASSWORD}]:
            with self.assertRaises(AuthError) as failed:
                self.accounts.login(body)
            self.assertEqual((failed.exception.status, failed.exception.message), (401, '邮箱或密码不正确'))
        for body in [{'email': 'not-an-email', 'password': PASSWORD}, {'email': 'a@b.edu', 'password': 'short'}, []]:
            with self.assertRaises(ValidationError):
                self.accounts.register(body)
        logged_in, token = self.accounts.login({'email': 'student@example.edu', 'password': PASSWORD})
        self.assertEqual(logged_in, user)
        self.assertEqual(self.accounts.user_for_token(token), user)
        self.assertIsNone(self.accounts.user_for_token(token + 'x'))
        self.assertEqual(self.accounts.logout(token), user)
        self.assertIsNone(self.accounts.user_for_token(token))

    def test_expired_session_is_rejected_and_removed(self):
        user = self.accounts.register({'email': 'student@example.edu', 'password': PASSWORD})
        token = self.accounts.create_session(user['id'], seconds=-1)
        self.assertIsNone(self.accounts.user_for_token(token))
        with closing(self.accounts.repository.connect()) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0], 0)

    def test_repeated_failures_are_throttled(self):
        self.accounts.register({'email': 'student@example.edu', 'password': PASSWORD})
        for _ in range(5):
            with self.assertRaises(AuthError) as failed:
                self.accounts.login({'email': 'student@example.edu', 'password': 'wrong-password'})
            self.assertEqual(failed.exception.status, 401)
        with self.assertRaises(AuthError) as throttled:
            self.accounts.login({'email': 'student@example.edu', 'password': PASSWORD})
        self.assertEqual(throttled.exception.status, 429)

    def test_stored_secrets_are_hashed(self):
        user = self.accounts.register({'email': 'student@example.edu', 'password': PASSWORD})
        _, token = self.accounts.login({'email': 'student@example.edu', 'password': PASSWORD})
        with closing(self.accounts.repository.connect()) as db:
            stored = db.execute('SELECT password_hash FROM users WHERE id=?', (user['id'],)).fetchone()[0]
            session = db.execute('SELECT token_hash FROM sessions').fetchone()[0]
        self.assertNotIn(PASSWORD, stored)
        self.assertTrue(stored.startswith('scrypt$'))
        self.assertNotIn(token, session)
        self.assertEqual(len(session), 64)


class AuthApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = CourseRepository(Path(self.temp.name) / 'test.sqlite3')
        if self._testMethodName.startswith('test_admin_'):
            self.owner = Accounts(self.repo).register({'email': 'owner@example.edu', 'password': PASSWORD})
            with patch.dict('os.environ', KEJI_ADMIN_EMAIL=self.owner['email'], KEJI_ADMIN_ID=self.owner['id']):
                self.accounts = Accounts(self.repo)
        else:
            self.accounts = Accounts(self.repo)
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), handler_for(self.repo, Path(self.temp.name), accounts=self.accounts))
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)
        self.base = f'http://127.0.0.1:{self.http.server_port}'

    def close(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join()
        self.http.RequestHandlerClass.replay_service.close()

    def admin_session(self):
        email = 'owner@example.edu'
        with patch.dict('os.environ', KEJI_ADMIN_EMAIL=email, KEJI_ADMIN_ID='other'):
            self.assertIsNone(Accounts(self.repo).admin_id)
        session = login(self.base, email)
        self.assertTrue(self.call('/api/auth/me', headers=session)[1]['user']['isAdmin'])
        return session

    def test_admin_teaching_login_isolation_and_reset(self):
        path = '/api/settings/teaching'
        first, second, admin = login(self.base), login(self.base, 'other@example.edu'), self.admin_session()
        user = self.call('/api/auth/me', headers=first)[1]['user']
        other = self.call('/api/auth/me', headers=second)[1]['user']
        first = dict(first, Origin=self.base)
        second = dict(second, Origin=self.base)
        state = dict(action='status', userId=user['id'])
        key = secrets.token_hex(16)
        sealed = base64.b64encode(secrets.token_bytes(90)).decode()
        save = dict(state, action='save', revision='', keyId=key, sealed=sealed)
        read = dict(state, action='open', revision=key)
        self.assertEqual(self.call(path, state, 'POST')[0], 401)
        for headers in (admin, second, dict(first, Origin='https://other.example')):
            self.assertEqual(self.call(path, save, 'POST', headers)[0], 403)
        for bad in (dict(save, password='discard'), dict(save, sealed='bad'), dict(save, keyId='bad')):
            self.assertEqual(self.call(path, bad, 'POST', first)[0], 400)
        self.assertEqual(self.call(path, save, 'POST', first)[:2], (200, {'revision': key}))
        self.assertEqual(self.call(path, save, 'POST', first)[0], 409)
        self.assertEqual(self.call(path, state, 'POST', first)[1], {'revision': key})
        self.assertEqual(self.call(path, read, 'POST', second)[0], 403)
        self.assertEqual(self.call(path, dict(state, userId=other['id']), 'POST', second)[1], {'revision': ''})
        self.assertEqual(self.call(path, read, 'POST', first)[1], {'sealed': sealed})
        reset = {'currentEmail': user['email'], 'password': PASSWORD + 'new'}
        self.assertEqual(self.call('/api/admin/users/' + user['id'] + '/reset', reset, 'POST', admin)[0], 200)
        self.assertEqual(self.call(path, read, 'POST', first)[0], 401)
        with closing(self.repo.connect()) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM teaching_logins').fetchone()[0], 0)

    def test_admin_permissions_and_list(self):
        admin = self.admin_session()
        student = login(self.base)
        path = '/api/admin/users'
        for headers, status in [(None, 401), (student, 403)]:
            self.assertEqual(self.call(path, headers=headers)[0], status)
            for action in ('email', 'reset', 'delete'):
                endpoint = path + '/' + self.owner['id'] + '/' + action
                self.assertEqual(self.call(endpoint, {}, 'POST', headers)[0], status)
                self.assertEqual(self.call(endpoint, {}, 'POST', admin)[0], 403)
        for url in ('/api/catalog', '/api/connector', '/api/replays'):
            self.assertEqual(self.call(url, headers=admin)[0], 403)
        self.assertEqual(self.call('/api/imports', BUNDLE, 'POST', admin)[0], 403)
        users = self.call(path, headers=admin)[1]['users']
        self.assertEqual(len(users), 1)
        self.assertEqual(set(users[0]), {'id', 'email', 'createdAt'})

    def test_admin_reset_invalidates_sessions_and_requires_new_password(self):
        admin = self.admin_session()
        sessions = [login(self.base), login(self.base)]
        user = self.call('/api/auth/me', headers=sessions[0])[1]['user']
        key = self.call('/api/connector', headers=sessions[0])[1]['pairingCode']
        path = '/api/admin/users/' + user['id'] + '/reset'
        temporary = secrets.token_hex(16)
        status, body, _ = self.call(path, {'currentEmail': user['email'], 'password': temporary}, 'POST', admin)
        self.assertEqual((status, body), (200, {'ok': True}))
        self.assertIsNone(self.accounts.user_for_connector(key))
        for session in sessions:
            self.assertEqual(self.call('/api/auth/me', headers=session)[0], 401)

        def attempt(password, **fields):
            return self.call('/api/auth/login', {'email': user['email'], 'password': password, **fields}, 'POST')

        self.assertEqual(attempt(PASSWORD)[0], 401)
        status, body, headers = attempt(temporary)
        self.assertEqual(status, 428)
        self.assertNotIn('Set-Cookie', headers)
        self.assertNotIn(temporary, json.dumps(body))
        self.assertEqual(attempt(temporary, newPassword=temporary)[0], 400)
        replacement = secrets.token_hex(12)
        self.assertEqual(attempt(temporary, newPassword=replacement)[0], 200)
        self.assertEqual(attempt(temporary)[0], 401)
        self.assertEqual(attempt(replacement)[0], 200)
        self.assertEqual(self.call(path, {'currentEmail': user['email'], 'password': temporary}, 'POST', admin)[0], 200)
        with closing(self.repo.connect()) as db, db:
            db.execute('UPDATE temporary_passwords SET expires_at=0')
        self.assertEqual(attempt(temporary, newPassword=replacement)[0], 401)

    def test_admin_rename_and_delete_leave_course_data_intact(self):
        admin = self.admin_session()
        student = login(self.base)
        self.assertEqual(self.call('/api/imports', BUNDLE, 'POST', student)[0], 200)
        user = self.call('/api/auth/me', headers=student)[1]['user']
        path = '/api/admin/users/' + user['id']
        data = {'currentEmail': user['email'], 'email': self.owner['email']}
        self.assertEqual(self.call(path + '/email', data, 'POST', admin)[0], 409)
        self.assertEqual(self.call('/api/auth/me', headers=student)[0], 200)
        data['email'] = 'new@example.edu'
        self.assertEqual(self.call(path + '/email', data, 'POST', admin)[0], 200)
        self.assertEqual(self.call('/api/auth/me', headers=student)[0], 401)
        self.assertEqual(self.call(path + '/delete', data, 'POST', admin)[0], 409)
        credentials = {'email': data['email'], 'password': PASSWORD}
        self.assertEqual(self.call('/api/auth/login', credentials, 'POST')[0], 200)
        self.assertEqual(self.call(path + '/delete', {'currentEmail': data['email']}, 'POST', admin)[0], 200)
        self.assertEqual(self.call('/api/auth/login', credentials, 'POST')[0], 401)
        with closing(self.repo.connect()) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM courses').fetchone()[0], 1)
            events = [tuple(row) for row in db.execute('SELECT * FROM account_events ORDER BY rowid')]
            self.assertEqual([row[:3] for row in events],
                             [(self.owner['id'], user['id'], action) for action in ('email', 'delete')])

    def call(self, path, body=None, method='GET', headers=None, raw=None):
        request = Request(self.base + path, data=raw if raw is not None else json.dumps(body).encode() if body is not None else None,
                          method=method, headers={'Content-Type': 'application/json', **(headers or {})})
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, json.load(response), response.headers
        except HTTPError as error:
            with error:
                return error.code, json.load(error), error.headers

    def test_register_login_me_and_logout(self):
        status, body, _ = self.call('/api/auth/register', {'email': 'student@example.edu', 'password': PASSWORD}, 'POST')
        self.assertEqual((status, body['user']['email']), (201, 'student@example.edu'))
        self.assertNotIn(PASSWORD, json.dumps(body))
        self.assertEqual(self.call('/api/auth/me')[0], 401)
        status, body, headers = self.call('/api/auth/login', {'email': 'student@example.edu', 'password': PASSWORD}, 'POST')
        self.assertEqual((status, body['user']['email']), (200, 'student@example.edu'))
        cookie = headers['Set-Cookie']
        for flag in ('HttpOnly', 'SameSite=Lax', 'Path=/', 'Max-Age=604800'):
            self.assertIn(flag, cookie)
        session = {'Cookie': cookie.split(';', 1)[0]}
        self.assertEqual(self.call('/api/auth/me', headers=session)[1]['user']['email'], 'student@example.edu')
        status, body, headers = self.call('/api/auth/logout', None, 'POST', session)
        self.assertEqual((status, body), (200, {'ok': True}))
        self.assertIn('Max-Age=0', headers['Set-Cookie'])
        self.assertEqual(self.call('/api/auth/me', headers=session)[0], 401)
        self.assertEqual(self.call('/api/auth/logout', None, 'POST')[0], 200)

    def test_unauthenticated_requests_cannot_read_or_write_courses(self):
        self.assertEqual(self.call('/api/health')[0], 200)
        for path in ['/api/catalog', '/api/connector', '/api/replays', '/api/capabilities', '/api/speech',
                     '/api/settings/ai', '/api/auth/me', '/api/missing', '/api/replays/' + 'f' * 24]:
            with self.subTest(path=path):
                status, body, _ = self.call(path)
                self.assertEqual((status, body), (401, {'error': '请先登录'}))
        writes = [('/api/imports', BUNDLE, 'POST'), ('/api/replays', {'courseId': 'se'}, 'POST'),
                  ('/api/courses', {'id': 'se', 'name': '软件工程'}, 'POST'),
                  ('/api/replays/preview', {}, 'POST'), ('/api/replays/merge', {}, 'POST'),
                  ('/api/replays/' + 'f' * 24 + '/captions', {}, 'POST'), ('/api/replays/' + 'f' * 24 + '/jobs', {}, 'POST'),
                  ('/api/replays/' + 'f' * 24 + '/tasks', {}, 'POST'), ('/api/settings/ai', {}, 'POST'),
                  ('/api/settings/ai/test', {}, 'POST'), ('/api/settings/ai/models', {}, 'POST'),
                  ('/api/speech/transcribe?language=zh', None, 'POST'), ('/api/deadlines/' + 'f' * 24, {'done': True}, 'PATCH'),
                  ('/api/tasks/' + 'f' * 24, {'done': True}, 'PATCH'),
                  ('/api/replays/' + 'f' * 24 + '/summary', {'baseVersion': 1}, 'PATCH')]
        for path, body, method in writes:
            with self.subTest(path=path):
                status, answer, _ = self.call(path, body, method, raw=b'RIFF' if body is None else None)
                self.assertEqual((status, answer), (401, {'error': '请先登录'}))
        self.assertEqual(self.call('/api/catalog', headers={'Cookie': 'keji_session=forged'})[0], 401)
        session = login(self.base)
        self.assertEqual(self.call('/api/catalog', headers=session)[1]['courses'], [])
        self.assertEqual(self.call('/api/imports', BUNDLE, 'POST', session)[0], 200)

    def test_captions_need_a_session_and_still_attach_with_one(self):
        session = login(self.base)
        self.assertEqual(self.call('/api/courses', {'id': 'se', 'name': '软件工程'}, 'POST', session)[0], 201)
        video = {'courseId': 'se', 'title': '原回放', 'filename': 'old.mp4', 'sourceKind': 'video', 'durationSeconds': 5,
                 'frames': [{'time': 2, 'jpeg': base64.b64encode(b'\xff\xd8\xff\xdbsource\xff\xd9').decode()}],
                 'sampling': {'mode': 'uniform', 'start': 1, 'end': 3, 'limit': 1}}
        status, created, _ = self.call('/api/replays', video, 'POST', session)
        self.assertEqual(status, 201)
        captions = {'filename': 'new.srt', 'content': '1\n00:00:00,800 --> 00:00:02,000\n口述\n'}
        status, body, _ = self.call(f'/api/replays/{created["id"]}/captions', captions, 'POST')
        self.assertEqual((status, body), (401, {'error': '请先登录'}))
        self.assertEqual(len(self.call('/api/replays', headers=session)[1]['replays']), 1)
        self.assertEqual(self.call(f'/api/replays/{created["id"]}/captions', captions, 'POST', session)[0], 201)
        self.assertEqual(len(self.call('/api/replays', headers=session)[1]['replays']), 3)

    def test_two_accounts_cannot_see_or_change_each_others_courses(self):
        alice, bob = login(self.base), login(self.base, email='other@example.edu')
        self.assertEqual(self.call('/api/imports', BUNDLE, 'POST', alice)[0], 200)
        replay = {'courseId': 'se', 'title': '甲的回放', 'filename': 'a.srt',
                  'content': '1\n00:00:00,000 --> 00:00:01,000\n甲的字幕\n'}
        status, created, _ = self.call('/api/replays', replay, 'POST', alice)
        self.assertEqual(status, 201)
        deadline = self.call('/api/catalog', headers=alice)[1]['deadlines'][0]['id']
        self.assertEqual(self.call(f'/api/deadlines/{deadline}', {'done': True}, 'PATCH', alice)[0], 200)
        class Summarizer:
            label = '测试模型'
            def summarize(self, replay):
                return {'chapters': [{'title': '甲', 'summary': '甲的字幕', 'cueIds': [replay['cues'][0]['id']]}]}
        self.http.RequestHandlerClass.replay_service.configure_ai(Summarizer())
        status, job, _ = self.call(f'/api/replays/{created["id"]}/jobs', {'provider': 'ai'}, 'POST', alice)
        self.assertEqual(status, 202)
        empty = self.call('/api/catalog', headers=bob)[1]
        self.assertEqual(empty.pop('revision'), '0:0:0')
        self.assertEqual(empty, {key: [] for key in empty})
        self.assertEqual(self.call('/api/catalog/revision', headers=bob)[1]['revision'], '0:0:0')
        self.assertEqual(self.call('/api/replays', headers=bob)[1]['replays'], [])
        denied = [(f'/api/replays/{created["id"]}', None, 'GET'), (f'/api/jobs/{job["id"]}', None, 'GET'),
                  (f'/api/deadlines/{deadline}', {'done': False}, 'PATCH'),
                  (f'/api/replays/{created["id"]}/captions', {'filename': 'b.srt', 'content': '1\n00:00:00,000 --> 00:00:01,000\n乙\n'}, 'POST'),
                  (f'/api/replays/{created["id"]}/jobs', {'provider': 'ai'}, 'POST'),
                  (f'/api/replays/{created["id"]}/tasks', {'confirmed': True, 'version': 1, 'chapterIds': ['p1']}, 'POST')]
        for path, body, method in denied:
            with self.subTest(path=path):
                self.assertEqual(self.call(path, body, method, bob)[0], 404)
        self.assertEqual(self.call(f'/api/records/{deadline}/history', headers=bob)[1], {'versions': []})
        # 乙导入同一门课和同一份字幕：编号相同，各存一份，甲的勾选不变。
        self.assertEqual(self.call('/api/imports', BUNDLE, 'POST', bob)[0], 200)
        status, his, _ = self.call('/api/replays', replay, 'POST', bob)
        self.assertEqual((status, his['id']), (201, created['id']))
        self.assertEqual(self.call(f'/api/deadlines/{deadline}', {'done': False}, 'PATCH', bob)[0], 200)
        mine, theirs = self.call('/api/catalog', headers=alice)[1], self.call('/api/catalog', headers=bob)[1]
        self.assertEqual((len(mine['courses']), len(mine['replays']), mine['deadlines'][0]['done']), (1, 1, True))
        self.assertEqual((len(theirs['courses']), len(theirs['replays']), theirs['deadlines'][0]['done']), (1, 1, False))

    def test_admin_delete_keeps_or_deletes_data_and_orphans_can_be_purged(self):
        import time
        from server.app import ROOT
        from server.material_files import MaterialStore
        admin = self.admin_session()

        class Summarizer:
            label = '测试模型'
            def summarize(self, replay):
                return {'chapters': [{'title': '一句', 'summary': '一句', 'cueIds': [replay['cues'][0]['id']]}]}
        self.http.RequestHandlerClass.replay_service.configure_ai(Summarizer())
        replay = {'courseId': 'se', 'title': '回放', 'filename': 'a.srt',
                  'content': '1\n00:00:00,000 --> 00:00:01,000\n一句\n'}
        file_body = {'filename': '第1讲.txt', 'contentBase64': base64.b64encode('课件'.encode()).decode()}

        def seed(session):
            self.assertEqual(self.call('/api/imports', BUNDLE, 'POST', session)[0], 200)
            material = self.call('/api/catalog', headers=session)[1]['materials'][0]
            self.assertEqual(self.call(f"/api/records/{material['id']}/files", file_body, 'POST', session)[0], 201)
            # 第二个文件存在另一个资料目录：删除账号数据时两个目录里的文件都要清掉。
            self.assertEqual(self.call('/api/materials/storage', {'directory': str(Path(self.temp.name) / 'slides')},
                                       'POST', session)[0], 200)
            second = {'filename': '第2讲.txt', 'contentBase64': base64.b64encode('课件二'.encode()).decode()}
            self.assertEqual(self.call(f"/api/records/{material['id']}/files", second, 'POST', session)[0], 201)
            rid = self.call('/api/replays', replay, 'POST', session)[1]['id']
            status, job, _ = self.call(f'/api/replays/{rid}/jobs', {'provider': 'ai'}, 'POST', session)
            self.assertEqual(status, 202)
            for _ in range(500):
                _, body, _ = self.call(f"/api/jobs/{job['id']}", headers=session)
                if body['status'] not in ('queued', 'running'):
                    break
                time.sleep(0.01)
            self.assertEqual(body['status'], 'succeeded')
            chapter = self.call(f'/api/replays/{rid}', headers=session)[1]['result']['chapters'][0]
            self.assertEqual(self.call(f'/api/replays/{rid}/tasks',
                                       {'confirmed': True, 'version': 1, 'chapterIds': [chapter['id']]}, 'POST', session)[0], 200)

        student = login(self.base)
        other = login(self.base, email='other@example.edu')
        keeper = login(self.base, email='keep@example.edu')
        for session in (student, other, keeper):
            seed(session)
        user = self.call('/api/auth/me', headers=student)[1]['user']
        other_user = self.call('/api/auth/me', headers=other)[1]['user']
        keeper_user = self.call('/api/auth/me', headers=keeper)[1]['user']
        store = MaterialStore(self.repo.path, ROOT)
        files = {name: [root / relative for root, relative in store.paths_of(uid)]
                 for name, uid in (('student', user['id']), ('other', other_user['id']), ('keeper', keeper_user['id']))}
        self.assertEqual({name: len(paths) for name, paths in files.items()}, {'student': 2, 'other': 2, 'keeper': 2})
        self.assertEqual({name: len({path.parent.parent.parent.parent for path in paths}) for name, paths in files.items()},
                         {'student': 2, 'other': 2, 'keeper': 2})
        self.assertTrue(all(path.is_file() for paths in files.values() for path in paths))
        path = '/api/admin/users/' + user['id']
        self.assertEqual(self.call(path + '/delete', {'currentEmail': user['email'], 'data': 'maybe'}, 'POST', admin)[0], 400)
        self.assertEqual(self.call('/api/auth/me', headers=student)[0], 200)
        self.assertEqual(self.call('/api/admin/orphans', headers=student)[0], 403)
        # 保留：账号删除，数据成为无主数据，文件仍在。
        self.assertEqual(self.call(path + '/delete', {'currentEmail': user['email'], 'data': 'keep'}, 'POST', admin)[0], 200)
        self.assertEqual(self.call('/api/auth/me', headers=student)[0], 401)
        orphans = self.call('/api/admin/orphans', headers=admin)[1]['orphans']
        self.assertEqual(len(orphans), 1)
        self.assertEqual((orphans[0]['userId'], orphans[0]['email'], orphans[0]['deletedBy']),
                         (user['id'], user['email'], self.owner['id']))
        self.assertEqual(orphans[0]['data'], {'courses': 1, 'records': 2, 'replays': 1, 'tasks': 1, 'files': 2, 'bytes': 15})
        self.assertTrue(all(path.is_file() for path in files['student']))
        # 一并删除：不留无主数据，文件也删除。
        self.assertEqual(self.call('/api/admin/users/' + other_user['id'] + '/delete',
                                   {'currentEmail': other_user['email'], 'data': 'delete'}, 'POST', admin)[0], 200)
        self.assertEqual([item['userId'] for item in self.call('/api/admin/orphans', headers=admin)[1]['orphans']], [user['id']])
        self.assertFalse(any(path.exists() for path in files['other']))
        self.assertFalse(MaterialStore(self.repo.path, ROOT).status(other_user['id'])['custom'])
        # 清除无主数据。
        self.assertEqual(self.call(f"/api/admin/orphans/{user['id']}/delete", {}, 'POST', admin)[0], 200)
        self.assertEqual(self.call('/api/admin/orphans', headers=admin)[1]['orphans'], [])
        self.assertEqual(self.call(f"/api/admin/orphans/{user['id']}/delete", {}, 'POST', admin)[0], 404)
        self.assertFalse(any(path.exists() for path in files['student']))
        self.assertFalse(MaterialStore(self.repo.path, ROOT).status(user['id'])['custom'])
        # 第三个学生的数据和文件不受影响。
        self.assertTrue(all(path.is_file() for path in files['keeper']))
        catalog = self.call('/api/catalog', headers=keeper)[1]
        self.assertEqual((len(catalog['courses']), len(catalog['materials']), len(catalog['replays']), len(catalog['tasks'])),
                         (1, 1, 1, 1))
        with closing(self.repo.connect()) as db:
            for table in ACCOUNT_TABLES:
                self.assertEqual(db.execute(f'SELECT COUNT(*) FROM {table} WHERE user_id IN (?,?)',
                                            (user['id'], other_user['id'])).fetchone()[0], 0)
            events = [row['action'] for row in db.execute('SELECT * FROM account_events ORDER BY rowid')]
        self.assertEqual(events, ['delete', 'delete-data', 'purge'])

    def test_wrong_password_is_explicit_and_throttled_without_leaking(self):
        self.call('/api/auth/register', {'email': 'student@example.edu', 'password': PASSWORD}, 'POST')
        for _ in range(5):
            status, body, _ = self.call('/api/auth/login', {'email': 'student@example.edu', 'password': 'wrong-password'}, 'POST')
            self.assertEqual((status, body), (401, {'error': '邮箱或密码不正确'}))
        status, body, _ = self.call('/api/auth/login', {'email': 'student@example.edu', 'password': PASSWORD}, 'POST')
        self.assertEqual((status, body), (429, {'error': '登录尝试过多，请十分钟后再试'}))
        self.assertNotIn('scrypt', json.dumps(body))

    def test_invalid_registration_payloads_are_rejected(self):
        for body in [{'email': 'not-an-email', 'password': PASSWORD}, {'email': 'a@b.edu', 'password': 'short'},
                     {'email': 'a@b.edu'}, [], 'text']:
            with self.subTest(body=body):
                self.assertEqual(self.call('/api/auth/register', body, 'POST')[0], 400)
        self.call('/api/auth/register', {'email': 'student@example.edu', 'password': PASSWORD}, 'POST')
        status, body, _ = self.call('/api/auth/register', {'email': 'Student@example.edu', 'password': PASSWORD}, 'POST')
        self.assertEqual((status, body), (409, {'error': '该邮箱已注册，请直接登录'}))

    def test_extension_pairing_needs_login_and_ends_with_logout(self):
        headers = {'Content-Type': 'application/json', 'Origin': 'chrome-extension://test'}
        self.assertEqual(self.call('/api/blackboard/imports', COLLECTION, 'POST', headers)[0], 400)
        session = login(self.base)
        key = self.call('/api/connector', headers=session)[1]['pairingCode']
        self.assertEqual(self.call('/api/blackboard/imports', COLLECTION, 'POST', {**headers, 'X-Keji-Key': key})[0], 200)
        self.call('/api/auth/logout', None, 'POST', session)
        self.assertEqual(self.call('/api/blackboard/imports', COLLECTION, 'POST', {**headers, 'X-Keji-Key': key})[0], 400)
