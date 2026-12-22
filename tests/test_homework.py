from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from server.app import handler_for
from server.auth import Accounts
from server.repository import CourseRepository
from support import current_user, login


COURSE = {'id': 'se', 'name': '测试课程'}
HOMEWORK = {'courseId': 'se', 'title': '测试报告', 'due': '2028-02-29T23:59:00+08:00',
            'submission': '上传 PDF', 'requirements': '附上测试记录', 'confirmed': True}


class HomeworkApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = CourseRepository(Path(tmp.name) / 'test.sqlite3')
        self.accounts = Accounts(self.repo)
        handler = handler_for(self.repo, Path(tmp.name), accounts=self.accounts)
        http = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        thread = threading.Thread(target=http.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        self.addCleanup(handler.replay_service.close)
        self.addCleanup(http.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(http.shutdown)
        self.base = f'http://127.0.0.1:{http.server_port}'
        self.student = login(self.base)
        self.call('POST', '/api/courses', COURSE, 201)

    def request(self, method, path, body, session=None):
        headers = self.student if session is None else session
        request = Request(self.base + path, method=method, headers={'Content-Type': 'application/json', **headers},
                          data=json.dumps(body).encode() if body is not None else None)
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            return response.code, json.load(response)

    def call(self, method, path, body=None, status=200, session=None):
        code, result = self.request(method, path, body, session)
        self.assertEqual(code, status, result)
        return result

    def test_confirm_update_history_and_completion(self):
        def revision():
            return self.call('GET', '/api/catalog/revision')['revision']

        initial = revision()
        saved = self.call('POST', '/api/homework', dict(HOMEWORK, id='forged', done=True), 201)
        key = saved['id']
        created = revision()
        self.assertNotEqual(initial, created)
        self.assertRegex(key, r'^[a-f0-9]{24}$')
        self.assertEqual(saved['version'], 1)
        item, = self.call('GET', '/api/catalog')['deadlines']
        self.assertTrue(item['manual'])
        self.assertFalse(item['done'])
        self.assertEqual(item['source'], {'title': '个人录入', 'url': '', 'locator': ''})
        self.call('PATCH', f'/api/deadlines/{key}', {'done': True})
        update = dict(HOMEWORK, baseVersion=1, due='2028-03-01T12:00:00+08:00', sourceText='延期到中午')
        url = f'/api/homework/{key}'
        revised = self.call('PATCH', url, update)
        self.assertNotEqual(created, revision())
        self.assertEqual(revised, {'id': key, 'version': 2})
        self.call('PATCH', url, dict(HOMEWORK, baseVersion=1), 409)
        self.assertEqual(self.call('PATCH', url, dict(update, baseVersion=2)), revised)
        versions = self.call('GET', f'/api/records/{key}/history')['versions']
        self.assertEqual([(v['version'], v['record']['due']) for v in versions], [(2, update['due']), (1, HOMEWORK['due'])])
        item, = self.call('GET', '/api/catalog')['deadlines']
        self.assertTrue(item['done'])
        self.assertEqual((item['source']['title'], item['sourceText']), ('粘贴通知', '延期到中午'))

    def test_invalid_input_never_creates_a_record(self):
        invalid = [{'confirmed': 1}, {'confirmed': False}, {'submission': ''}, {'title': '文' * 201},
                   {'requirements': ' '}, {'requirements': '文' * 5001}, {'sourceText': '文' * 10001},
                   {'submission': '文' * 501}, {'courseId': []}, {'due': '2027-02-29T10:00:00+08:00'},
                   {'due': '2028-02-29T23:59:00Z'}, {'due': '2028-02-29T23:59'}, {'due': '2028-02-29T24:00:00+08:00'},
                   {'due': '2028-02-29T23:60:00+08:00'}, {'due': '2028-02-29T23:59:01+08:00'}]
        for overrides in invalid:
            with self.subTest(field=next(iter(overrides)), due=overrides.get("due")):
                self.call('POST', '/api/homework', {**HOMEWORK, **overrides}, 400)
        self.call('POST', '/api/homework', dict(HOMEWORK, courseId='missing'), 404)
        self.assertEqual(self.call('GET', '/api/catalog')['deadlines'], [])

    def test_student_session_and_owner_required(self):
        key = self.call('POST', '/api/homework', HOMEWORK, 201)['id']
        other = login(self.base, 'other@example.edu')
        admin = login(self.base, 'admin@example.edu')
        self.accounts.admin_id = current_user(self.base, admin)
        for session, status in [({}, 401), (admin, 403), (other, 404)]:
            self.call('POST', '/api/homework', HOMEWORK, status, session)
            self.call('PATCH', f'/api/homework/{key}', dict(HOMEWORK, baseVersion=1), status, session)
        self.assertEqual(self.call('GET', f'/api/records/{key}/history', session=other)['versions'], [])
        self.call('POST', '/api/courses', COURSE, 201, other)
        self.call('POST', '/api/homework', HOMEWORK, 201, other)
        self.call('PATCH', f'/api/homework/{key}', dict(HOMEWORK, baseVersion=1), 404, other)

    def test_no_duplicate_at_same_instant_or_edit_of_imported_source(self):
        imported = {'title': HOMEWORK['title'], 'due': '2028-02-29T15:59:00Z',
                    'source': {'title': '课程页', 'url': 'https://example.edu/notes'}}
        self.call('POST', '/api/imports', {'course': COURSE, 'deadlines': [imported]})
        source, = self.call('GET', '/api/catalog')['deadlines']
        self.call('POST', '/api/homework', HOMEWORK, 409)
        update = dict(HOMEWORK, baseVersion=1)
        self.call('PATCH', '/api/homework/' + source['id'], update, 404)
        url = '/api/homework/' + self.call('POST', '/api/homework', dict(HOMEWORK, title='其他'), 201)['id']
        self.call('PATCH', url, update, 409)
        self.call('PATCH', url, dict(update, courseId='other'), 400)
        self.call('PATCH', url, dict(update, baseVersion=True), 400)
        self.call('PATCH', url, dict(update, confirmed=False), 400)
        self.assertEqual([item['version'] for item in self.call('GET', '/api/catalog')['deadlines']], [1, 1])

    def test_later_import_does_not_block_personal_requirements_edit(self):
        key = self.call('POST', '/api/homework', HOMEWORK, 201)['id']
        imported = {'title': HOMEWORK['title'], 'due': '2028-02-29T15:59:00Z',
                    'source': {'title': '课程页', 'url': 'https://example.edu/notes'}}
        self.call('POST', '/api/imports', {'course': COURSE, 'deadlines': [imported]})
        source, = [d for d in self.call('GET', '/api/catalog')['deadlines'] if d['id'] != key]
        url = f'/api/homework/{key}'
        edit = dict(HOMEWORK, baseVersion=1, requirements='附上截图')
        self.assertEqual(self.call('PATCH', url, edit), {'id': key, 'version': 2})
        items = {d['id']: d for d in self.call('GET', '/api/catalog')['deadlines']}
        self.assertEqual(items[source['id']], source)
        self.assertEqual(items[key]['requirements'], edit['requirements'])
        self.call('PATCH', url, dict(edit, baseVersion=2, due='2028-03-01T12:00:00+08:00'))
        self.call('PATCH', url, dict(edit, baseVersion=3), 409)

    def test_concurrent_creation_and_edit(self):
        def race(method, path, bodies):
            start = threading.Barrier(2, timeout=5)

            def send(body):
                start.wait()
                return self.request(method, path, body)[0]

            with ThreadPoolExecutor(max_workers=2) as pool:
                return sorted(pool.map(send, bodies))

        self.assertEqual(race('POST', '/api/homework', [HOMEWORK, HOMEWORK]), [201, 409])
        item, = self.call('GET', '/api/catalog')['deadlines']
        edits = [dict(HOMEWORK, baseVersion=1, title=t) for t in ('修订甲', '修订乙')]
        self.assertEqual(race('PATCH', '/api/homework/' + item['id'], edits), [200, 409])

    def test_history_failure_rolls_back_current_version(self):
        key = self.call('POST', '/api/homework', HOMEWORK, 201)['id']
        with closing(self.repo.connect()) as db, db:
            db.execute("CREATE TRIGGER fail BEFORE INSERT ON history BEGIN SELECT RAISE(ABORT, 'fail'); END")
        self.call('PATCH', f'/api/homework/{key}', dict(HOMEWORK, title='修订', baseVersion=1), 500)
        item, = self.call('GET', '/api/catalog')['deadlines']
        self.assertEqual((item['version'], item['title']), (1, HOMEWORK['title']))
