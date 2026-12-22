from contextlib import closing
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from server.app import handler_for
from server.domain import CourseImport
from server.repository import CourseRepository
from server.material_files import MaterialStore
from support import current_user, login
from tools.keji_agent import GUIDE, TOOLS, command, dispatch, channel_events


class NativeToolTests(unittest.TestCase):
    def assert_client_defaults(self, cmd):
        overrides = {'--tools', '--disallowedTools', '--strict-mcp-config', '--setting-sources',
                     '--permission-mode', '--ignore-user-config', '--disable', '--sandbox',
                     '--dangerously-skip-permissions', '--dangerously-bypass-approvals-and-sandbox'}
        self.assertFalse(overrides.intersection(cmd))
        self.assertFalse(any(arg.startswith('web_search=') or '.enabled_tools=' in arg for arg in cmd))

    def test_course_agent_adds_keji_without_replacing_client_tools(self):
        self.assertNotIn('只调用 keji MCP 工具', GUIDE)
        for provider in ('codex', 'claude', 'claude-cogai'):
            for background in (True, False):
                with self.subTest(provider=provider, background=background):
                    cmd = command(provider, 8765, background)
                    self.assert_client_defaults(cmd)
                    if provider == 'codex':
                        settings = [cmd[i + 1] for i, arg in enumerate(cmd) if arg == '-c']
                        self.assertTrue(settings)
                        self.assertTrue(all(s.startswith('mcp_servers.keji.') for s in settings))
                        self.assertEqual(cmd[-1], '-')
                    else:
                        allowed = cmd[cmd.index('--allowedTools') + 1].split(',')
                        self.assertEqual(set(allowed), {'mcp__keji__' + name for name in TOOLS})
                        self.assertIn(GUIDE, cmd)

    def test_replay_uses_native_defaults_and_keeps_summary_contract(self):
        from server.ai_services import NativeSummary
        replay = {'cues': [{'id': 'c00001', 'text': '样例字幕'}]}
        for provider in ('codex', 'claude', 'claude-cogai'):
            with self.subTest(provider=provider), patch('server.local_agent.prepare', return_value=('client', {})), \
                    patch('server.ai_services.subprocess.run') as run:
                run.return_value.stdout = b'{"chapters":[]}'
                self.assertEqual(NativeSummary(provider, 'profile').summarize(replay), {'chapters': []})
                cmd = run.call_args.args[0]
                self.assert_client_defaults(cmd)
                self.assertEqual(cmd[0], 'client')
                self.assertIn('exec' if provider == 'codex' else '-p', cmd)
                prompt = run.call_args.kwargs['input'].decode()
                self.assertIn('cueIds', prompt)
                self.assertIn('可使用客户端提供的工具', prompt)
                self.assertNotIn('不执行工具', prompt)


class AgentTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.repo = CourseRepository(root/'test.db')
        handler = handler_for(self.repo, root)
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        thread = threading.Thread(target=server.serve_forever, args=(0.03,), daemon=True)
        thread.start()
        self.addCleanup(handler.replay_service.close)
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.port = server.server_port
        self.base = f'http://127.0.0.1:{self.port}'
        self.auth = login(self.base)
        self.uid = current_user(self.base, self.auth)
        self.store = MaterialStore(self.repo.path, root)
        self.ids = {}
        for cid in ('one','two'):
            data = dict(course=dict(id=cid, name=cid), materials=[dict(title='Lecture', content='sample '+cid,
                        category='课程通知', source=dict(title='portal', url='https://example.org/'+cid))])
            result = self.repo.save_import(self.uid, CourseImport.parse(data))
            self.ids[cid] = result['materials'][0]['id']

    def post(self, path, data, headers=None, status=200):
        req = Request(self.base+path, json.dumps(data).encode(),
                      headers={'Content-Type':'application/json', **(self.auth if headers is None else headers)})
        try:
            res = urlopen(req, timeout=3)
        except HTTPError as exc:
            res = exc
        with closing(res):
            out = json.load(res)
            self.assertEqual(res.code, status, out)
            return out

    def web(self, action, status=200, **options):
        return self.post('/api/agent', dict(action=action, courseId='one', **options), status=status)

    def native(self, name, status=200, **args):
        return self.post('/api/agent/native', dict(name=name, args=args), self.header, status)

    def pair(self, provider='codex'):
        code = self.web('pair', provider=provider)['code']
        data = dict(name='connect', provider=provider)
        headers = {'X-Keji-Agent': code}
        self.post('/api/agent/native', data, {**headers, **self.auth}, 400)
        self.post('/api/agent/native', data, {**headers, 'Origin':'https://example.org'}, 400)
        key = self.post('/api/agent/native', data, headers)['key']
        self.post('/api/agent/native', data, headers, 400)
        self.header = {'X-Keji-Agent': key}
        self.assertNotIn(key, json.dumps(self.web('status')))
        return self.web('ask', skill='course-qa', question='What?')['turns'][-1]['id']

    def test_course_bound_pairing_citations_and_cancellation(self):
        turn = self.pair()
        self.assertEqual(self.native('get_request')['turn'], turn)
        self.assertEqual(self.native('list_courses', turn=turn)['items'][0]['name'], 'one')
        self.native('read_material', 400, turn=turn, recordId=self.ids['two'])
        self.native('publish_answer', 400, turn=turn, answer='invented [S22]')
        self.native('unknown_tool', 400, turn=turn)
        rows = self.native('get_announcements', turn=turn)['items']
        self.assertEqual([r['text'] for r in rows], ['sample one'])
        self.native('publish_answer', turn=turn, answer='sample [S2]')
        last = self.web('status')['turns'][-1]
        self.assertEqual(set(last['sources']), {'S2'})
        self.assertEqual(last['sources']['S2']['excerpt'], 'sample one')
        turn2 = self.web('ask', skill='exam-preparation', question='More?')['turns'][-1]['id']
        self.assertEqual(self.native('get_request')['previous'][0]['question'], 'What?')
        self.native('search_materials', 400, turn=turn)
        self.web('cancel', turn=turn2)
        self.native('search_materials', 400, turn=turn2)
        self.web('clear')
        self.native('poll', 400)

    def test_attachments_and_session_isolation(self):
        turn = self.pair('claude-cogai')
        other = login(self.base, email='another@example.edu')
        self.assertEqual(self.post('/api/agent', dict(action='status'), other), {})
        self.post('/api/agent', dict(action='pair', courseId='one', provider='codex'), other, 400)
        for cid in ('one','two'):
            self.store.save_bytes(self.uid, self.ids[cid], 'demo.txt', ('file '+cid).encode())
        args = dict(turn=turn, recordId=self.ids['one'])
        item = self.native('read_material', **args)['items'][0]
        file_id = item['files'][0]['id']
        self.native('read_material', 400, **args, fileId='../demo.txt')
        self.native('read_material', 400, **args, fileId=file_id, page=0)
        self.assertEqual(self.native('read_material', **args, fileId=file_id)['items'][0]['text'], 'file one')
        self.post('/api/auth/logout', {})
        self.native('get_request', 400)

    def test_stdio_exchange_and_allowlist(self):
        turn = self.pair('claude')
        calls = [('initialize', {'protocolVersion':'2025-06-18'}), ('tools/list', {}),
                 ('tools/call', {'name':'get_request'}), ('tools/call', {'name':'disconnect'})]
        wire = ''.join(json.dumps(dict(jsonrpc='2.0', id=i, method=m, params=p))+'\n'
                       for i,(m,p) in enumerate(calls))
        proc = subprocess.run([sys.executable,'tools/keji_agent.py','stdio','--port',str(self.port)],
                              input=wire, text=True, capture_output=True, timeout=8, check=True,
                              env=dict(os.environ, KEJI_AGENT_LINK=self.header['X-Keji-Agent']))
        init, listing, task, denied = map(json.loads, proc.stdout.splitlines())
        self.assertEqual(init['result']['protocolVersion'], '2025-06-18')
        self.assertEqual(len(listing['result']['tools']), 11)
        self.assertEqual(json.loads(task['result']['content'][0]['text'])['turn'], turn)
        self.assertIn('error', denied)
        self.assertIsNone(dispatch(dict(method='notifications/initialized'), None))
        for provider in ('codex','claude','claude-cogai'):
            self.assertNotIn(self.header['X-Keji-Agent'], str(command(provider, self.port)))

    def test_channel_only_notifies_new_queued_turns(self):
        messages = []
        tasks = iter([('idle', None), ('queued', 'a'), ('queued', 'a'),
                      ('working', 'a'), ('cancelled', 'a'), ('queued', 'b')])

        def poll():
            task = next(tasks, None)
            if not task:
                raise ValueError('expired')
            return dict(state=task[0], turn=task[1], question='hidden')

        class NoDelay:
            def wait(self, seconds):
                return False

        channel_events(poll, messages.append, NoDelay())
        self.assertEqual([m['params']['meta']['turn'] for m in messages], ['a', 'b'])
        self.assertTrue(all(m['method'] == 'notifications/claude/channel' for m in messages))
        self.assertNotIn('hidden', json.dumps(messages))
        for provider in ('claude', 'claude-cogai'):
            cmd = command(provider, self.port)
            self.assertIn('server:keji', cmd)
            self.assertIn('--channel', json.loads(cmd[cmd.index('--mcp-config')+1])['mcpServers']['keji']['args'])
        self.assertNotIn('server:keji', command('codex', self.port))

    def test_one_click_is_owner_only_and_uses_local_profile(self):
        config = Path(self.repo.path).with_name('agent-local.json')
        config.write_text(json.dumps(dict(userId=self.uid, codex='~/private-profile')))
        self.assertEqual(self.web('status'), {'available': ['codex']})
        other = login(self.base, email='not-owner@example.edu')
        with patch('server.local_agent.prepare', return_value=('codex', {})) as prepare:
            self.post('/api/agent', dict(action='launch', provider='codex', courseId='one'), other, 400)
            self.web('launch', 400, provider='claude')
            prepare.assert_not_called()
            room = self.web('launch', provider='codex', directory='/ignored')
            prepare.assert_called_once_with('codex', '~/private-profile')
        self.assertTrue(room['connected'] and room['local'])
        self.assertIsNone(room['code'])
        self.assertNotIn('private-profile', json.dumps(room))
        self.assertNotIn('command', room)
        with patch('server.local_agent.run_turn') as run:
            event = threading.Event()
            run.side_effect = lambda *args: event.set()
            self.web('ask', skill='course-qa', question='test')
            self.assertTrue(event.wait(2))
            run.assert_called_once()
            self.web('ask', 409, skill='course-qa', question='duplicate')
        config.unlink()
        self.web('ask', 400, skill='course-qa', question='after revoke')
        self.web('clear')

    def test_background_command_does_not_use_channel_or_shell_alias(self):
        for provider in ('claude', 'claude-cogai'):
            cmd = command(provider, self.port, background=True)
            self.assertEqual(cmd[0], 'claude')
            self.assertIn('--no-session-persistence', cmd)
            self.assertNotIn('server:keji', cmd)
            self.assertNotIn('--channel', json.loads(cmd[cmd.index('--mcp-config')+1])['mcpServers']['keji']['args'])

    def test_shared_choice_retains_profiles_and_rejects_unavailable_switch(self):
        from server.ai_services import Services, NativeSummary
        from server.ai_settings import AISettings
        from server.domain import ValidationError
        from unittest.mock import Mock
        folder = Path(self.repo.path).parent
        config = folder/'agent-local.json'
        config.write_text(json.dumps(dict(userId=self.uid, codex='~/private')))
        settings = AISettings(folder/'ai-config.json', Mock())
        hub = Services(self.repo, settings)
        initial = hub.status(self.uid)
        self.assertEqual(initial['configured'], ['codex'])
        self.assertEqual(initial['active'], '')
        with patch('server.local_agent.prepare') as prepare:
            def action(name, provider):
                return hub.update(self.uid, dict(action=name, provider=provider, revision=settings.revision))
            (folder/'.claude-cogai').mkdir()
            with patch('server.local_agent.Path.home', return_value=folder):
                action('configure', 'claude-cogai')
            prepare.assert_called_with('claude-cogai', '~/.claude-cogai')
            self.assertEqual(action('select','claude-cogai')['active'], 'claude-cogai')
            self.assertEqual(Services(self.repo, settings).current(self.uid), 'claude-cogai')
            self.assertIsInstance(hub.replay(self.uid, {}), NativeSummary)
            self.assertEqual(hub.status('other')['configured'], [])
            self.assertNotIn('private', json.dumps(hub.status(self.uid)))
            prepare.side_effect = ValidationError('not logged in')
            with self.assertRaises(ValidationError):
                action('select','codex')
            self.assertEqual(hub.current(self.uid), 'claude-cogai')
            prepare.side_effect = None
            state = hub.update(self.uid, dict(action='save', baseUrl='http://localhost:8000/v1',
                               model='demo', revision=settings.revision))
            self.assertEqual(state['active'], 'api')
            self.assertEqual(len(state['configured']), 3)
            self.assertEqual(action('select', 'codex')['model'], 'demo')
            self.assertEqual(action('select', 'api')['active'], 'api')
            self.assertIsNone(hub.replay(self.uid, {}))

    def test_directory_edit_and_unlink(self):
        folder = Path(self.repo.path).parent
        profile = folder/'.codex-school'
        profile.mkdir()
        config = folder/'agent-local.json'
        config.write_text(json.dumps(dict(userId=self.uid, codex='~/.codex', claude='~/.claude')))
        def update(action, status=200, **opts):
            from urllib.request import Request, urlopen
            with urlopen(Request(self.base+'/api/settings/ai', headers=self.auth)) as res:
                rev = json.load(res)['revision']
            return self.post('/api/settings/ai', dict(revision=rev, provider='codex', action=action, **opts),status=status)
        with patch('server.local_agent.Path.home', return_value=folder), patch('server.local_agent.prepare',return_value=('codex',{})) as probe:
            update('configure', 400, directory='~/.ssh')
            probe.assert_not_called()
            self.assertEqual(update('configure', directory=str(profile))['directories']['codex'],'~/.codex-school')
            update('select')
            self.assertTrue(self.web('launch', provider='codex')['connected'])
            update('unlink',400)
            self.assertTrue(self.web('status')['connected'])
            state = update('unlink',confirmed=True)
            self.assertEqual(state['configured'],['claude'])
            self.assertEqual(state['active'],'')
            self.assertFalse(self.web('status')['connected'])
            self.assertTrue(profile.is_dir())
            self.assertEqual(update('configure',directory='~/.codex-school')['active'],'')
