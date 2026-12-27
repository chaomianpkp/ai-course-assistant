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
    def assert_restricted(self, cmd, provider):
        self.assertNotIn('--dangerously-bypass-approvals-and-sandbox', cmd)
        self.assertNotIn('--dangerously-skip-permissions', cmd)
        if provider == 'codex':
            self.assertIn('--ignore-user-config', cmd)
            self.assertIn('--no-subagents', cmd)
            self.assertEqual(cmd[cmd.index('--sandbox') + 1], 'read-only')
            self.assertEqual(cmd[cmd.index('--web-search') + 1], 'disabled')
            disabled = {cmd[i + 1] for i, arg in enumerate(cmd) if arg == '--disable'}
            self.assertTrue({'shell_tool', 'unified_exec', 'apps', 'plugins', 'hooks',
                             'computer_use', 'code_mode', 'multi_agent', 'multi_agent_v2',
                             'view_image', 'image_generation', 'goals'} <= disabled)
        else:
            self.assertEqual(cmd[cmd.index('--tools') + 1], '')
            self.assertIn('--strict-mcp-config', cmd)
            self.assertEqual(cmd[cmd.index('--setting-sources') + 1], '')
            self.assertEqual(cmd[cmd.index('--permission-mode') + 1], 'dontAsk')
            self.assertTrue(json.loads(cmd[cmd.index('--settings') + 1])['disableAllHooks'])

    def test_course_agent_only_registers_keji_tools(self):
        for provider in ('codex', 'claude', 'claude-cogai'):
            for background in (True, False):
                with self.subTest(provider=provider, background=background):
                    cmd = command(provider, 8765, background)
                    self.assert_restricted(cmd, provider)
                    if provider == 'codex':
                        settings = [cmd[i + 1] for i, arg in enumerate(cmd) if arg == '-c']
                        self.assertIn('mcp_servers.keji.enabled_tools=' + json.dumps(list(TOOLS)), settings)
                        self.assertTrue(all(s.startswith('mcp_servers.keji.') for s in settings))
                        self.assertEqual(cmd[-1], '-')
                    else:
                        allowed = cmd[cmd.index('--allowedTools') + 1].split(',')
                        self.assertEqual(set(allowed), {'mcp__keji__' + name for name in TOOLS})
                        self.assertIn(GUIDE, cmd)

    def test_replay_disables_tools_and_keeps_summary_contract(self):
        from server.ai_services import NativeSummary
        replay = {'cues': [{'id': 'c00001', 'text': '样例字幕'}]}
        for provider in ('codex', 'claude', 'claude-cogai'):
            with self.subTest(provider=provider), patch('server.local_agent.prepare', return_value=('client', {})), \
                    patch('server.ai_services.subprocess.run') as run:
                run.return_value.stdout = b'{"chapters":[]}'
                self.assertEqual(NativeSummary(provider, 'profile').summarize(replay), {'chapters': []})
                cmd = run.call_args.args[0]
                self.assert_restricted(cmd, provider)
                self.assertEqual(cmd[0], 'client')
                self.assertIn('exec' if provider == 'codex' else '-p', cmd)
                prompt = run.call_args.kwargs['input'].decode()
                self.assertIn('cueIds', prompt)
                self.assertIn('不执行工具', prompt)
                self.assertNotIn('--mcp-config', cmd)
                self.assertNotIn('-c', cmd)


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

    def study_call(self, item='', data=None, status=200, headers=None):
        path = self.base + '/api/study' + ('/' + item if item else '')
        req = Request(path, None if data is None else json.dumps(data).encode(),
                      headers={'Content-Type': 'application/json', **(self.auth if headers is None else headers)},
                      method='GET' if data is None else 'PATCH')
        try:
            response = urlopen(req, timeout=5)
        except HTTPError as exc:
            response = exc
        with closing(response):
            out = json.load(response)
            self.assertEqual(response.code, status, out)
            return out

    def start_study(self, product, record=''):
        if not hasattr(self, 'header'):
            self.web('cancel', turn=self.pair())
        skill = 'homework-assistant' if product == 'draft' else 'exam-preparation'
        turn = self.web('ask', skill=skill, question='复习计划', recordId=record, product=product)['turns'][-1]['id']
        info = self.native('get_request', turn=turn)
        self.assertIn('本轮交付要求', info['instructions'])
        self.native('search_materials', turn=turn)
        return turn

    def homework_id(self):
        return self.repo.save_homework(self.uid, dict(courseId='one', title='读书报告',
            due='2026-12-26T12:00:00+08:00', confirmed=True, submission='在线', requirements='概述第一章'))['id']

    def test_draft_edits_confirmations_and_account_boundaries(self):
        record = self.homework_id()
        turn = self.start_study('draft', record)
        self.native('publish_answer', 400, turn=turn, answer='未读取作业要求 [S1]')
        self.native('list_assignments', turn=turn)
        self.native('publish_answer', 400, turn=turn, answer='引言 [S1]\n\n缺少依据')
        self.native('publish_answer', turn=turn, answer='第一段 [S1]')
        item = self.web('status')['turns'][-1]['studyId']
        self.assertIsNone(self.study_call(item)['confirmedAt'])
        other = login(self.base, 'other@example.edu')
        self.study_call(item, headers={}, status=401)
        self.study_call(item, headers=other, status=404)
        self.study_call(item, {'action':'confirm'}, headers=other, status=404)
        self.assertEqual(self.study_call(headers=other)['items'], [])
        self.study_call(item, {'action':'confirm'})
        confirmed = self.study_call(item)
        self.assertTrue(confirmed['confirmedAt'])
        self.study_call(item, {'action':'edit', 'content':'更新 [S99]'}, 400)
        edit = {'action':'edit', 'content':'修订内容 [S1]'}
        new = self.study_call(item, edit)['id']
        self.study_call(item, edit, 409)
        self.study_call(item, {'action':'confirm'}, 409)
        self.web('clear')
        self.assertEqual(self.study_call(item), confirmed)
        detail = self.study_call(new)
        self.assertEqual(detail['version'], 2)
        self.assertIsNone(detail['confirmedAt'])
        self.assertEqual(detail['sources']['S1']['excerpt'], 'sample one')
        self.assertFalse(self.repo.catalog(self.uid)['deadlines'][0]['done'])
        self.repo.save_homework(self.uid, dict(courseId='one', title='读书报告',
            due='2026-12-26T12:00:00+08:00', confirmed=True, submission='在线',
            requirements='要求变更', baseVersion=1), record)
        self.study_call(new, {'action':'confirm'}, 409)

    def test_missing_materials_do_not_become_a_confirmable_draft(self):
        turn = self.start_study('draft', self.homework_id())
        self.native('publish_answer', turn=turn, answer='材料不足，请补充实验数据 [S1]')
        item = self.study_call()['items'][0]
        self.assertEqual(item['kind'], 'gap')
        self.study_call(item['id'], dict(action='confirm'), 400)
        self.web('ask', 400, skill='homework-assistant', question='草稿', product='draft')
        self.web('ask', 400, skill='course-qa', question='模拟卷', product='quiz')
        self.web('ask', 400, skill='homework-assistant', question='草稿', product='draft', recordId=self.ids['one'])

    def test_quiz_grading_repeat_attempts_and_invalid_papers(self):
        turn = self.start_study('quiz')
        q = dict(prompt='选出首字母', options=['a', 'b', 'c', 'd'], answer='A', explanation='第一项 [S1]')
        for invalid in (dict(q, options=['a']*4), dict(q, answer='F'), dict(q, explanation='缺少依据'),
                        dict(q, explanation='伪造 [S7]'), dict(q, score=90)):
            self.native('publish_answer', 400, turn=turn,
                        answer=json.dumps(dict(title='练习', questions=[q, invalid]), ensure_ascii=False))
        self.assertEqual(self.study_call()['items'], [])
        valid = dict(title='练习', questions=[q, dict(q, prompt='选末项', answer='D', explanation='末项 [S1]')])
        self.native('publish_answer', turn=turn, answer=json.dumps(valid, ensure_ascii=False))
        self.assertNotIn('第一项', json.dumps(self.web('status'), ensure_ascii=False))
        item = self.study_call()['items'][0]['id']
        self.assertNotIn('answer', self.study_call(item)['questions'][0])
        submit = dict(action='submit', attemptId='a'*36, answers=['A', 'B'])
        for bad in (dict(submit, answers=[True,'A']), dict(submit, answers=['A']), dict(submit, score=100)):
            self.study_call(item, bad, 400)
        self.study_call(item, submit)
        self.study_call(item, submit)
        self.study_call(item, dict(submit, answers=['A','D']), 409)
        self.study_call(item, dict(submit, attemptId='b'*36, answers=['A','D']))
        detail = self.study_call(item)
        self.assertEqual([a['correct'] for a in detail['attempts']], [2,1])
        self.assertEqual(detail['questions'][0]['explanation'], '第一项 [S1]')
        other = login(self.base, 'another@example.edu')
        self.study_call(item, submit, 404, headers=other)
        from server.repository import delete_account_data
        with closing(self.repo.connect()) as db, db:
            removed = delete_account_data(db, self.uid)
            self.assertEqual(removed['study_items'], 1)
            self.assertEqual(removed['study_attempts'], 2)

    def test_first_sync_of_requirements_invalidates_old_and_pending_drafts(self):
        source = dict(title='作业页', url='https://example.org/one/new')
        bundle = dict(course=dict(id='one', name='one'), materials=[],
                      deadlines=[dict(title='实验', due='2026-12-28T12:00:00+08:00', source=source)])
        self.repo.save_import(self.uid, CourseImport.parse(bundle))
        record = self.repo.catalog(self.uid)['deadlines'][0]['id']

        def begin():
            turn = self.start_study('draft', record)
            self.native('list_assignments', turn=turn)
            return turn

        self.native('publish_answer', turn=begin(), answer='初稿 [S1]')
        item = self.study_call()['items'][0]['id']
        self.assertTrue(self.study_call(item)['current'])
        pending = begin()
        bundle['materials'] = [dict(title='实验', category='作业要求', content='附实验报告', source=source)]
        self.repo.save_import(self.uid, CourseImport.parse(bundle))
        self.assertFalse(self.study_call(item)['current'])
        self.study_call(item, dict(action='confirm'), 409)
        self.study_call(item, dict(action='edit', content='旧稿 [S1]'), 409)
        self.native('publish_answer', 400, turn=pending, answer='旧稿 [S1]')
        self.assertEqual(len(self.study_call()['items']), 1)
        self.assertIsNone(self.study_call(item)['confirmedAt'])
        self.web('cancel', turn=pending)
        self.native('publish_answer', turn=begin(), answer='补充实验报告 [S1]')
        fresh = next(row['id'] for row in self.study_call()['items'] if row['id'] != item)
        self.assertTrue(self.study_call(fresh)['current'])
        self.study_call(fresh, dict(action='confirm'))
        self.assertIsNotNone(self.study_call(fresh)['confirmedAt'])

    def test_synced_requirements_changing_invalidates_the_matching_draft(self):
        source = dict(title='作业页', url='https://example.org/one/task')
        requirement = dict(title='实验', category='作业要求', content='原要求', source=source)
        bundle = dict(course=dict(id='one', name='one'), materials=[requirement],
                      deadlines=[dict(title='实验', due='2026-12-28T12:00:00+08:00', source=source)])
        saved = self.repo.save_import(self.uid, CourseImport.parse(bundle))
        turn = self.start_study('draft', saved['materials'][0]['id'])
        self.native('list_assignments', turn=turn)
        self.native('publish_answer', turn=turn, answer='初稿 [S1]')
        item = self.study_call()['items'][0]
        self.assertEqual(item['recordId'], self.repo.catalog(self.uid)['deadlines'][0]['id'])
        self.assertTrue(self.study_call(item['id'])['current'])
        requirement['content'] = '补充一份实验报告'
        self.repo.save_import(self.uid, CourseImport.parse(bundle))
        self.assertFalse(self.study_call(item['id'])['current'])
        self.study_call(item['id'], {'action':'confirm'}, 409)

    def test_custom_api_quiz_requires_real_sources_and_hides_answers(self):
        from server.ai_services import Services, api_turn
        from unittest.mock import Mock

        client = Mock(model='mock', json_mode=True)
        done = threading.Event()

        def run(*args):
            try:
                api_turn(*args)
            finally:
                done.set()

        def reply(**result):
            return {'choices': [{'message': {'content': json.dumps(result)}}]}

        with patch.object(Services, 'current', return_value='api'), patch.object(Services, 'api', return_value=client), \
                patch('server.agent.api_turn', run):
            self.web('launch', provider='api')
            for ref, expected in [('S9', 'failed'), ('S1', 'done')]:
                done.clear()
                quiz = dict(title='练习', questions=[dict(prompt='选第一项', options=['甲', '乙', '丙', '丁'],
                                                      answer='A', explanation=f'甲排第一 [{ref}]')])
                client._request.side_effect = [reply(tool='search_materials', args={}), reply(answer=quiz)]
                self.web('ask', skill='exam-preparation', product='quiz', question='出题')
                self.assertTrue(done.wait(3))
                turn = self.web('status')['turns'][-1]
                self.assertEqual(turn['state'], expected)
                self.assertNotIn('甲排第一', json.dumps(turn, ensure_ascii=False))
                if expected == 'failed':
                    self.assertEqual(self.study_call()['items'], [])
                else:
                    self.assertNotIn('explanation', self.study_call(turn['studyId'])['questions'][0])

    def test_direct_study_is_separate_from_chat_and_does_not_publish_late_results(self):
        from server.ai_services import Services
        from queue import Queue

        chat = self.pair()
        self.native('get_request', turn=chat)
        payload = dict(product='outline', skill='exam-preparation', question='课前复习', provider='claude')
        self.web('generate', 400, **payload)
        self.assertFalse(self.web('study-status')['ready'])
        workers = Queue()
        with patch.object(Services, 'current', return_value='claude'), \
                patch('server.local_agent.profiles', return_value={'claude': '~/demo'}), \
                patch('server.local_agent.prepare', return_value=('claude', {})), \
                patch('server.local_agent.run_turn', side_effect=lambda *args: workers.put(args)):
            self.web('generate', 400, **dict(payload, product=''))
            self.web('generate', 400, **dict(payload, provider='codex'))
            self.web('generate', 400, **dict(payload, recordId=self.ids['two']))
            self.assertNotIn('task', self.web('study-status'))
            task = self.web('generate', **payload)['task']
            self.assertEqual(task['state'], 'queued')
            first = workers.get(timeout=2)
            self.web('generate', 409, **payload)
            self.web('study-cancel', 409, turn='stale')
            self.assertEqual(self.web('study-status')['task']['id'], task['id'])
            other = login(self.base, 'study-other@example.edu')
            self.assertNotIn('task', self.post('/api/agent', {'action':'study-status'}, other))
            self.assertEqual(self.web('study-cancel', turn=task['id'])['task']['state'], 'cancelled')
            self.post('/api/agent/native', dict(name='publish_answer', args=dict(turn=task['id'], answer='迟到 [S1]')),
                      {'X-Keji-Agent':first[-2]}, 400)
            self.assertEqual(self.study_call()['items'], [])
            second = self.post('/api/agent', dict(payload, courseId='two', action='generate'))['task']
            key = workers.get(timeout=2)[-2]
            self.assertNotEqual(first[-2], key)

            def call(name, **args):
                return self.post('/api/agent/native', dict(name=name, args=dict(turn=second['id'], **args)),
                                 {'X-Keji-Agent':key})

            info = call('get_request')
            self.assertEqual(info['course'], 'two')
            self.assertEqual(info['previous'], [])
            self.assertEqual(call('search_materials')['items'][0]['text'], 'sample two')
            call('publish_answer', answer='第二门课 [S1]')
            status = self.web('study-status')
            self.assertNotIn(key, json.dumps(status))
            self.assertEqual(self.study_call(status['task']['studyId'])['courseId'], 'two')
            self.assertEqual(self.web('status')['turns'][-1]['id'], chat)
            self.assertEqual(self.native('poll')['state'], 'working')
