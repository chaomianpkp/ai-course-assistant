"""Public origin, local-only operations and account persistence on a real HTTP listener."""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest

from server.app import handler_for
from server.deployment import Deployment
from server.repository import CourseRepository
from support import EMAIL, PASSWORD

ORIGIN = 'http://192.0.2.4:18080'
USER = dict(email=EMAIL, password=PASSWORD)


class DeploymentTests(unittest.TestCase):
    def test_default_local_and_explicit_public_address(self):
        self.assertIsNone(Deployment.parse('127.0.0.1', 8765, ''))
        for origin in ('', '*', 'http://0.0.0.0:80', 'http://192.0.2.4:0', ORIGIN + '/',
                       ORIGIN + '/path', ORIGIN + '?x', 'http://user@192.0.2.4', 'ftp://192.0.2.4'):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                Deployment.parse('0.0.0.0', 8765, origin)
        for port in (-1, 0, 65536):
            with self.assertRaises(ValueError):
                Deployment.parse('127.0.0.1', port, ORIGIN)
        self.assertEqual(Deployment.parse('0.0.0.0', 8765, ORIGIN).host, '192.0.2.4:18080')

    def start(self, origin=ORIGIN):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.deployment = Deployment.parse('127.0.0.1', 8765, origin)
        repo = CourseRepository(Path(root.name) / 'courses.sqlite3')
        handler = handler_for(repo, deployment=self.deployment)
        self.addCleanup(handler.replay_service.close)
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        self.addCleanup(self.http.server_close)
        worker = threading.Thread(target=self.http.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.http.shutdown)

    def call(self, path, status=200, body=None, cookie='', method=None, **headers):
        conn = HTTPConnection('127.0.0.1', self.http.server_port, timeout=5)
        try:
            headers.setdefault('Host', self.deployment.host)
            if cookie:
                headers['Cookie'] = cookie
            if body is not None:
                headers.setdefault('Origin', self.deployment.origin)
                headers['Content-Type'] = 'application/json'
            conn.request(method or ('GET' if body is None else 'POST'), '/api/' + path,
                         json.dumps(body) if body is not None else None, headers)
            response = conn.getresponse()
            payload = json.loads(response.read())
            self.assertEqual(response.status, status, (path, payload))
            return payload, response.getheader('Set-Cookie', '')
        finally:
            conn.close()

    def login(self, user=USER):
        self.call('auth/register', 201, user)
        return self.call('auth/login', 200, user)[1].split(';')[0]

    def test_origin_and_session(self):
        self.start()
        self.assertEqual(self.call('health')[0]['mode'], 'server')
        self.call('health', 403, Host='localhost:8765')
        self.call('catalog', 401)
        self.call('auth/register', 403, USER, Origin='http://localhost:5173')
        self.call('auth/register', 403, method='POST')
        self.call('auth/login', 403, USER, Host='192.0.2.4:8765')
        cookie = self.login()
        self.assertTrue(self.call('auth/me', cookie=cookie)[0]['user']['shared'])
        self.call('catalog', 403, cookie=cookie, Origin='null')
        self.call('auth/logout', 200, {}, cookie)
        self.call('catalog', 401, cookie=cookie)

    def test_shared_server_blocks_personal_tools(self):
        self.start('https://192.0.2.4')
        cookie = self.login()
        self.assertIn('; Secure', self.call('auth/login', 200, USER)[1])
        for endpoint in ('settings/teaching', 'materials/storage', 'agent/native', 'settings/ai',
                         'settings/ai/models', 'settings/ai/test', 'blackboard/imports'):
            self.call(endpoint, 403, {}, cookie)
        self.call('connector', 403, cookie=cookie)
        self.call('agent', 403, dict(action='pair'), cookie)
        self.call('agent', 403, dict(action='launch', provider='codex'), cookie)
        self.assertNotIn('baseUrl', self.call('settings/ai', cookie=cookie)[0])
        self.call('agent', 200, dict(action='status'), cookie)

    def test_two_sessions_and_another_account(self):
        self.start()
        first = self.login()
        bundle = json.loads((Path(__file__).resolve().parents[1] / 'examples/software-engineering.json').read_text(encoding='utf8'))
        self.call('imports', 200, bundle, first)
        deadline = self.call('catalog', cookie=first)[0]['deadlines'][0]['id']
        self.call('deadlines/' + deadline, 403, {'done': True}, first, 'PATCH', Origin='http://localhost:5173')
        self.call('deadlines/' + deadline, 200, {'done': True}, first, 'PATCH')
        second = self.call('auth/login', 200, USER)[1].split(';')[0]
        self.assertTrue(self.call('catalog', cookie=second)[0]['deadlines'][0]['done'])
        other = self.login(dict(USER, email='other@example.edu'))
        self.assertEqual(self.call('catalog', cookie=other)[0]['courses'], [])
