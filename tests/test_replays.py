import base64
import copy
import json
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from server.app import handler_for
from server.ai_services import NativeSummary
from server.domain import ValidationError
from server.repository import CourseRepository
from server.replays import ConflictError, QueueFullError, ReplayRepository, ReplayService
from support import current_user, login
from server.subtitles import parse_replay, parse_subtitles
from server.summarizers import ExtractiveSummarizer, GenerationError, OpenAICompatibleSummarizer, validate_summary

USER, OTHER = 'student-1', 'student-2'

ROOT = Path(__file__).resolve().parents[1]
SRT = (ROOT / 'examples/replay-demo.srt').read_text(encoding='utf-8')


def payload(course='se', content=SRT):
    return {'courseId': course, 'title': '合成示例课程回放', 'filename': 'sample.srt', 'content': content}


def wait_job(repo, job_id, user_id=USER):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        job = repo.job(user_id, job_id)
        if job['status'] in ('succeeded', 'failed'):
            return job
        time.sleep(0.01)
    raise AssertionError('Job did not finish')


class SubtitleTests(unittest.TestCase):
    def test_srt_unicode_multiline_and_actual_times(self):
        cues = parse_subtitles('\ufeff' + SRT.replace('\n', '\r\n'), '字幕.srt')
        self.assertEqual(len(cues), 16)
        self.assertEqual(cues[0]['start'], 0)
        self.assertEqual(cues[0]['end'], 18.5)
        self.assertEqual(cues[-1]['end'], 385)

    def test_vtt_identifiers_notes_settings_and_markup(self):
        vtt = 'WEBVTT\n\nNOTE generated captions\nignore\n\nSTYLE\n::cue { color: red; }\n\nintro\n00:01.000 --> 00:03.500 align:start\n<v Teacher>课程 &amp; <b>知识</b>\n第二行\n'
        self.assertEqual(parse_subtitles(vtt, 'x.vtt'), [{'id': 'c00001', 'start': 1, 'end': 3.5, 'text': '课程 & 知识\n第二行'}])

    def test_malformed_empty_untimed_and_non_increasing_files_fail(self):
        inputs = ['', '普通文本', '1\n00:00:04,000 --> 00:00:01,000\n错误',
                  '1\n00:60:00,000 --> 00:61:00,000\n错误',
                  '1\n00:00:01,000 --> 00:00:02,000\n',
                  '1\n00:00:03,000 --> 00:00:04,000\nA\n\n2\n00:00:01,000 --> 00:00:02,000\nB']
        for value in inputs:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                parse_subtitles(value, 'x.srt')
        with self.assertRaises(ValidationError): parse_subtitles(SRT, 'x.mp4')
        with self.assertRaises(ValidationError): parse_subtitles(SRT, 'x.vtt')

    def test_size_and_actual_media_duration_limits(self):
        with self.assertRaises(ValidationError): parse_subtitles('中' * (2 * 1024 * 1024), 'x.srt')
        for duration in [True, 1, '500', float('nan'), float('inf')]:
            with self.subTest(duration=duration), self.assertRaises(ValidationError):
                parse_replay(dict(payload(), durationSeconds=duration))
        self.assertEqual(parse_replay(dict(payload(), durationSeconds=400))['duration'], 400)

    def test_sources_and_filename_are_untrusted(self):
        for source in ['javascript:alert(1)', 'file:///c:/private', 'https://a.test/?token=secret']:
            with self.assertRaises(ValidationError): parse_replay(dict(payload(), sourceUrl=source))
        self.assertEqual(parse_replay(dict(payload(), filename='C:\\private\\sample.srt'))['filename'], 'sample.srt')

    def test_local_summary_uses_real_excerpts_and_covers_last_section(self):
        replay = parse_replay(payload())
        result = validate_summary(ExtractiveSummarizer().summarize(replay), replay['cues'])
        self.assertGreater(len(result['chapters']), 1)
        self.assertGreater(result['chapters'][-1]['end'], replay['duration'] * 0.75)
        for chapter in result['chapters']:
            self.assertTrue(chapter['citations'])
            for citation in chapter['citations']:
                self.assertIn(citation['text'], chapter['summary'])
                self.assertIn(citation, replay['cues'])

    def test_output_citations_cannot_invent_times_or_sources(self):
        cues = parse_replay(payload())['cues']
        chapter = {'title': '要点', 'summary': '内容', 'cueIds': ['c00001'], 'start': 9999, 'citations': [{'text': '伪造'}]}
        result = validate_summary({'chapters': [chapter]}, cues)
        self.assertEqual(result['chapters'][0]['citations'], [cues[0]])
        for ids in [[], ['unknown'], [True]]:
            with self.assertRaises(ValidationError): validate_summary({'chapters': [dict(chapter, cueIds=ids)]}, cues)
        repeated = validate_summary({'chapters': [dict(chapter, cueIds=['c00001'] * 21)]}, cues)
        self.assertEqual(repeated['chapters'][0]['cueIds'], ['c00001'])
        many = [{'id': f'c{i:05d}', 'start': i, 'end': i + 0.5, 'text': 't'} for i in range(1, 31)]
        spread = validate_summary({'chapters': [{'title': '要点', 'summary': '内容', 'cueIds': [c['id'] for c in many]}]}, many)
        self.assertEqual(len(spread['chapters'][0]['cueIds']), 20)
        self.assertEqual(spread['chapters'][0]['cueIds'][0], 'c00001')
        self.assertEqual(spread['chapters'][0]['cueIds'][-1], 'c00030')


class RepositoryFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.courses = CourseRepository(Path(self.temp.name) / 'courses.sqlite3')
        self.courses.create_course(USER, {'id': 'se', 'name': '软件工程'})
        self.repo = ReplayRepository(self.courses)
        self.rid = self.repo.import_replay(USER, payload())['id']

    def summarized(self):
        replay = self.repo.get(USER, self.rid)
        return self.repo.save_result(USER, self.rid, ExtractiveSummarizer().summarize(replay), 'local')


class ReplayStoreTests(RepositoryFixture):
    def test_backup_and_restore_preserve_versions_tasks_and_course_metadata(self):
        from tools.backup import backup_database
        self.summarized()
        task = self.repo.confirm_task(USER, self.rid, {'confirmed': True, 'version': 1, 'chapterIds': ['p1']})
        self.repo.set_task_done(USER, task['id'], True)
        target = backup_database(self.courses.path, Path(self.temp.name) / 'backup.sqlite3')
        restored_courses = CourseRepository(target)
        restored = ReplayRepository(restored_courses)
        self.assertEqual(restored_courses.catalog(USER), self.courses.catalog(USER))
        self.assertEqual(restored.get(USER, self.rid), self.repo.get(USER, self.rid))
        self.assertEqual(restored.tasks(USER), self.repo.tasks(USER))
        with self.assertRaises(FileExistsError): backup_database(self.courses.path, target)

    def test_duplicate_normalized_subtitle_and_cross_course_isolation(self):
        same = self.repo.import_replay(USER, dict(payload(content=SRT.replace('\n', '\r\n')), filename='renamed.srt', title='new title'))
        self.assertTrue(same['duplicate'])
        self.assertEqual(same['id'], self.rid)
        with self.assertRaises(ValidationError): self.repo.import_replay(USER, payload(course='missing'))
        self.courses.create_course(USER, {'id': 'other', 'name': '另一门课'})
        other = self.repo.import_replay(USER, payload(course='other'))
        self.assertNotEqual(other['id'], self.rid)
        self.assertEqual(len(self.repo.list(USER)), 2)

    def test_reimport_never_overwrites_saved_summary_and_task(self):
        version = self.summarized()
        task = self.repo.confirm_task(USER, self.rid, {'confirmed': True, 'version': version['version'], 'chapterIds': ['p1']})
        self.repo.set_task_done(USER, task['id'], True)
        self.repo.import_replay(USER, payload())
        reopened = ReplayRepository(CourseRepository(self.courses.path))
        self.assertEqual(reopened.get(USER, self.rid)['result']['version'], 1)
        self.assertTrue(reopened.tasks(USER)[0]['done'])

    def test_versions_are_immutable_and_stale_edits_conflict(self):
        first = self.summarized()
        changed = copy.deepcopy(first)
        changed['chapters'][0]['summary'] = '人工核对后的要点'
        second = self.repo.save_result(USER, self.rid, changed, 'manual', expected_version=1)
        self.assertEqual(second['version'], 2)
        self.assertEqual(self.repo.version(USER, self.rid, 1), first)
        with self.assertRaises(ConflictError): self.repo.save_result(USER, self.rid, first, 'manual', expected_version=1)
        self.assertEqual(self.repo.get(USER, self.rid)['result']['version'], 2)

    def test_confirmation_required_and_repeated_clicks_create_one_task(self):
        self.summarized()
        for body in [{}, {'confirmed': False}, {'confirmed': True, 'version': 1, 'chapterIds': ['unknown']}]:
            with self.assertRaises(ValidationError): self.repo.confirm_task(USER, self.rid, body)
        self.assertEqual(self.repo.tasks(USER), [])
        body = {'confirmed': True, 'version': 1, 'chapterIds': ['p1']}
        self.assertFalse(self.repo.confirm_task(USER, self.rid, body)['duplicate'])
        self.assertTrue(self.repo.confirm_task(USER, self.rid, body)['duplicate'])
        self.assertEqual(len(self.repo.tasks(USER)), 1)
        self.summarized()
        self.repo.confirm_task(USER, self.rid, dict(body, version=2))
        self.assertEqual(self.repo.tasks(USER)[0]['version'], 1)
        with self.assertRaises(KeyError): self.repo.set_task_done(USER, 'missing', True)

    def test_course_creation_is_idempotent_and_does_not_rename_existing(self):
        self.courses.create_course(USER, {'id': 'se', 'name': '软件工程'})
        with self.assertRaises(ValidationError): self.courses.create_course(USER, {'id': 'se', 'name': '其他课程'})
        with self.assertRaises(ValidationError): self.courses.create_course(USER, {'id': 'bad id', 'name': '课程'})

    def test_restart_marks_interrupted_jobs_failed_and_retains_results(self):
        self.summarized()
        job, _ = self.repo.create_job(USER, self.rid, 'local', 25)
        self.repo.running(job['id'])
        service = ReplayService(self.repo)
        self.addCleanup(service.close)
        self.assertEqual(self.repo.job(USER, job['id'])['errorCode'], 'INTERRUPTED')
        self.assertEqual(self.repo.get(USER, self.rid)['result']['version'], 1)

    def test_detail_is_one_snapshot_while_a_job_commits(self):
        self.summarized()
        job, _ = self.repo.create_job(USER, self.rid, 'local', 25)
        pending = ExtractiveSummarizer().summarize(self.repo.get(USER, self.rid))
        reached, resume, paused = threading.Event(), threading.Event(), []
        self.addCleanup(resume.set)
        original = self.repo._last_job

        def pausing(db, user_id, replay_id):
            # Hold the first detail read between its version list and its job lookup.
            if not paused:
                paused.append(True)
                reached.set()
                resume.wait(5)
            return original(db, user_id, replay_id)

        self.repo._last_job = pausing
        detail = {}
        reader = threading.Thread(target=lambda: detail.update(self.repo.get(USER, self.rid)), daemon=True)
        reader.start()
        self.assertTrue(reached.wait(5))
        writer = threading.Thread(target=lambda: self.repo.save_result(USER, self.rid, pending, 'local', job_id=job['id']), daemon=True)
        writer.start()
        writer.join(1)
        resume.set()
        reader.join(5)
        writer.join(15)
        self.repo._last_job = original
        # The read either sees the whole commit or none of it, never a finished job with the old version list.
        self.assertEqual([v['version'] for v in detail['versions']], [1])
        self.assertEqual(detail['job']['status'], 'queued')
        self.assertEqual(detail['result']['version'], 1)
        self.assertEqual(self.repo.get(USER, self.rid)['result']['version'], 2)

    def test_list_is_one_snapshot_while_a_job_commits(self):
        self.summarized()
        job, _ = self.repo.create_job(USER, self.rid, 'local', 25)
        pending = ExtractiveSummarizer().summarize(self.repo.get(USER, self.rid))
        reached, resume, paused = threading.Event(), threading.Event(), []
        self.addCleanup(resume.set)
        original = self.repo._last_job

        def pausing(db, user_id, replay_id):
            # Hold the first list read between a row's version count and its job lookup.
            if not paused:
                paused.append(True)
                reached.set()
                resume.wait(5)
            return original(db, user_id, replay_id)

        self.repo._last_job = pausing
        listing = {}
        reader = threading.Thread(target=lambda: listing.update(replays=self.repo.list(USER)), daemon=True)
        reader.start()
        self.assertTrue(reached.wait(5))
        writer = threading.Thread(target=lambda: self.repo.save_result(USER, self.rid, pending, 'local', job_id=job['id']), daemon=True)
        writer.start()
        writer.join(1)
        resume.set()
        reader.join(5)
        writer.join(15)
        self.repo._last_job = original
        # The row either shows the finished job with its new version count or the queued job with the old one.
        self.assertEqual((listing['replays'][0]['latestVersion'], listing['replays'][0]['job']['status']), (1, 'queued'))
        self.assertEqual(self.repo.list(USER)[0]['latestVersion'], 2)


class ServiceTests(RepositoryFixture):
    def test_ten_jobs_use_at_most_five_default_workers(self):
        gate, lock = threading.Event(), threading.Lock()
        counts = {'active': 0, 'max': 0}
        class Blocking:
            label = 'Concurrency test'
            def summarize(self, replay):
                with lock:
                    counts['active'] += 1
                    counts['max'] = max(counts['max'], counts['active'])
                gate.wait(5)
                with lock: counts['active'] -= 1
                return ExtractiveSummarizer().summarize(replay)
        service = ReplayService(self.repo, ai=Blocking())
        self.addCleanup(service.close)
        self.addCleanup(gate.set)
        ids = [self.repo.import_replay(USER, payload(content=SRT.replace('需求描述', f'并发课程{i}')))['id'] for i in range(10)]
        jobs = [service.submit(USER, rid, 'ai') for rid in ids]
        deadline = time.monotonic() + 2
        while counts['max'] < 5 and time.monotonic() < deadline: time.sleep(0.01)
        self.assertEqual(counts['max'], 5)
        self.assertTrue(any(self.repo.job(USER, job['id'])['status'] == 'queued' for job in jobs))
        gate.set()
        for job in jobs: self.assertEqual(wait_job(self.repo, job['id'])['status'], 'succeeded')
        self.assertEqual(counts['max'], 5)

    def test_async_success_does_not_create_task_implicitly(self):
        class Succeeding:
            label = 'Stub provider'
            def summarize(self, replay): return ExtractiveSummarizer().summarize(replay)
        service = ReplayService(self.repo, ai=Succeeding())
        self.addCleanup(service.close)
        job = service.submit(USER, self.rid, 'ai')
        self.assertEqual(wait_job(self.repo, job['id'])['status'], 'succeeded')
        self.assertEqual(self.repo.tasks(USER), [])
        self.assertEqual(self.repo.get(USER, self.rid)['result']['provider'], 'ai')

    def test_failure_retry_and_old_result_preservation(self):
        self.summarized()
        class Failing:
            label = 'Test provider'
            def summarize(self, replay): raise GenerationError('AI_TIMEOUT', '模型请求超时')
        service = ReplayService(self.repo, ai=Failing())
        self.addCleanup(service.close)
        failed = wait_job(self.repo, service.submit(USER, self.rid, 'ai')['id'])
        self.assertEqual(failed['errorCode'], 'AI_TIMEOUT')
        self.assertEqual(self.repo.get(USER, self.rid)['result']['version'], 1)
        class Succeeding:
            label = 'Retry provider'
            def summarize(self, replay): return ExtractiveSummarizer().summarize(replay)
        service.configure_ai(Succeeding())
        succeeded = wait_job(self.repo, service.submit(USER, self.rid, 'ai')['id'])
        self.assertEqual(succeeded['status'], 'succeeded')
        self.assertEqual(self.repo.get(USER, self.rid)['result']['version'], 2)

    def test_invalid_model_output_is_not_saved(self):
        class Invalid:
            label = 'Test provider'
            def summarize(self, replay): return {'chapters': [{'title': 'fake', 'summary': 'fake', 'cueIds': ['fake']}]}
        service = ReplayService(self.repo, ai=Invalid())
        self.addCleanup(service.close)
        job = wait_job(self.repo, service.submit(USER, self.rid, 'ai')['id'])
        self.assertEqual(job['errorCode'], 'INVALID_RESULT')
        self.assertIsNone(self.repo.get(USER, self.rid)['result'])

    def test_exception_does_not_expose_credentials(self):
        class Failing:
            label = 'Test provider'
            def summarize(self, replay): raise RuntimeError('SECRET_KEY private source text')
        service = ReplayService(self.repo, ai=Failing())
        self.addCleanup(service.close)
        job = wait_job(self.repo, service.submit(USER, self.rid, 'ai')['id'])
        self.assertNotIn('SECRET', json.dumps(job))

    def test_bounded_concurrency_queue_and_same_target_dedup(self):
        gate, lock = threading.Event(), threading.Lock()
        counts = {'active': 0, 'max': 0}
        class Blocking:
            label = 'Test provider'
            def summarize(self, replay):
                with lock:
                    counts['active'] += 1
                    counts['max'] = max(counts['active'], counts['max'])
                gate.wait(5)
                with lock: counts['active'] -= 1
                return ExtractiveSummarizer().summarize(replay)
        service = ReplayService(self.repo, ai=Blocking(), workers=2, queue_size=1)
        self.addCleanup(service.close)
        self.addCleanup(gate.set)
        first = service.submit(USER, self.rid, 'ai')
        duplicate = service.submit(USER, self.rid, 'ai')
        self.assertEqual(first['id'], duplicate['id'])
        self.assertTrue(duplicate['duplicate'])
        ids = [self.repo.import_replay(USER, payload(content=SRT.replace('需求描述', f'需求描述{i}')))['id'] for i in range(3)]
        jobs = [first] + [service.submit(USER, rid, 'ai') for rid in ids[:2]]
        with self.assertRaises(QueueFullError): service.submit(USER, ids[2], 'ai')
        gate.set()
        for job in jobs: self.assertEqual(wait_job(self.repo, job['id'])['status'], 'succeeded')
        self.assertLessEqual(counts['max'], 2)

    def test_saved_courseware_file_is_attached_and_unknown_page_keeps_the_previous_summary(self):
        from server.domain import CourseImport
        from server.material_files import MaterialStore
        content = '1\n00:00:01,000 --> 00:00:04,000\n回归测试要覆盖修改点\n'
        replay_id = self.repo.import_replay(USER, payload(content=content))['id']
        self.repo.save_result(USER, replay_id, ExtractiveSummarizer().summarize(self.repo.get(USER, replay_id)), 'local')
        source = {'title': '课件', 'url': 'https://course.example/slides', 'locator': '第1讲'}
        bundle = CourseImport.parse({'course': {'id': 'se', 'name': '软件工程'}, 'materials': [
            {'title': '第1讲课件', 'category': '课件', 'content': '目录', 'source': source}]})
        record_id = self.courses.save_import(USER, bundle)['materials'][0]['id']
        store = MaterialStore(self.courses.path, ROOT)
        pdf = b'%PDF-1.1\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n3 0 obj << /Type /Page /Parent 2 0 R >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF'
        saved = store.save(USER, record_id, {'filename': 'notes.pdf', 'contentBase64': base64.b64encode(pdf).decode()})
        material = {'recordId': record_id, 'fileId': saved['id']}
        seen = {}

        class Recording:
            label = 'Courseware test'
            def summarize(self, replay):
                seen['bytes'] = replay['_material']['data']
                cue = replay['cues'][0]['id']
                page = 'p9' if seen.get('fail') else 'p1'
                return {'chapters': [{'title': '回归测试', 'summary': '回归测试要覆盖修改点。',
                                      'cueIds': [cue], 'pageIds': [page]}]}

        service = ReplayService(self.repo, ai=Recording())
        service.materials = store
        self.addCleanup(service.close)
        with self.assertRaises(ValidationError):
            service.submit(USER, replay_id, 'local', material=material)
        done = wait_job(self.repo, service.submit(USER, replay_id, 'ai', material=material)['id'])
        self.assertEqual(done['status'], 'succeeded')
        self.assertEqual(seen['bytes'], pdf)
        chapter = self.repo.get(USER, replay_id)['result']['chapters'][0]
        self.assertEqual(chapter['pages'][0]['page'], 1)
        self.assertNotIn('text', chapter['pages'][0])
        self.assertIn('回归测试', chapter['summary'])
        self.assertNotIn('字幕指出', chapter['summary'])
        task = self.repo.confirm_task(USER, replay_id, {'confirmed': True, 'version': chapter and self.repo.get(USER, replay_id)['result']['version'],
                                                   'chapterIds': [chapter['id']]})
        snapshot = self.repo.tasks(USER)[0]['chapters'][0]
        self.assertEqual(snapshot['pages'][0]['filename'], 'notes.pdf')
        self.assertEqual((snapshot['start'], snapshot['end']), (1, 4))
        self.assertFalse(task['duplicate'])
        seen['fail'] = True
        failed = wait_job(self.repo, service.submit(USER, replay_id, 'ai', material=material)['id'])
        self.assertEqual(failed['errorCode'], 'INVALID_RESULT')
        self.assertEqual(self.repo.get(USER, replay_id)['result']['version'], 2)
        self.assertEqual(self.repo.get(USER, replay_id)['result']['provider'], 'ai')

    def test_unconfigured_provider_cannot_run(self):
        service = ReplayService(self.repo)
        self.addCleanup(service.close)
        self.assertFalse(service.capabilities()['aiConfigured'])
        for provider in ['ai', 'local', [], None]:
            with self.assertRaises(ValidationError): service.submit(USER, self.rid, provider)


class ReplayApiTests(RepositoryFixture):
    def setUp(self):
        super().setUp()
        self.service = ReplayService(self.repo)
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), handler_for(self.courses, replay_service=self.service))
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)
        base = f'http://127.0.0.1:{self.http.server_port}'
        self.session = login(base)
        # Seed through the repository under the same account the HTTP session belongs to.
        self.user = current_user(base, self.session)
        self.courses.create_course(self.user, {'id': 'se', 'name': '软件工程'})
        self.rid = self.repo.import_replay(self.user, payload())['id']

    def close(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join()
        self.service.close()

    def request(self, path, body=None, method='GET', headers=None):
        req = Request(f'http://127.0.0.1:{self.http.server_port}{path}',
                      data=json.dumps(body).encode() if body is not None else None,
                      headers={'Content-Type': 'application/json', **self.session, **(headers or {})}, method=method)
        try:
            with urlopen(req, timeout=5) as response: return response.status, json.load(response)
        except HTTPError as error:
            with error: return error.code, json.load(error)

    def test_complete_http_workflow_and_persistence(self):
        self.assertEqual(self.request('/api/replays/preview', payload(), 'POST')[1]['cueCount'], 16)
        self.assertEqual(self.request('/api/replays', payload(), 'POST')[1]['duplicate'], True)
        class Succeeding:
            label = 'API stub'
            def summarize(self, replay): return ExtractiveSummarizer().summarize(replay)
        self.service.configure_ai(Succeeding())
        self.addCleanup(lambda: self.service.configure_ai(None))
        status, job = self.request(f'/api/replays/{self.rid}/jobs', {'provider': 'ai'}, 'POST')
        self.assertEqual(status, 202)
        self.assertEqual(wait_job(self.repo, job['id'], self.user)['status'], 'succeeded')
        self.assertEqual(self.request(f'/api/jobs/{job["id"]}')[1]['status'], 'succeeded')
        detail = self.request(f'/api/replays/{self.rid}')[1]
        body = {'confirmed': True, 'version': 1, 'chapterIds': [detail['result']['chapters'][0]['id']]}
        task = self.request(f'/api/replays/{self.rid}/tasks', body, 'POST')[1]
        self.assertEqual(self.request(f'/api/tasks/{task["id"]}', {'done': True}, 'PATCH')[0], 200)
        self.assertTrue(self.request('/api/catalog')[1]['tasks'][0]['done'])
        changed = dict(detail['result'], baseVersion=1)
        changed['chapters'][0]['summary'] = '人工编辑'
        self.assertEqual(self.request(f'/api/replays/{self.rid}/summary', changed, 'PATCH')[0], 200)
        self.assertEqual(self.request(f'/api/replays/{self.rid}/summary', changed, 'PATCH')[0], 409)
        self.assertNotEqual(self.request(f'/api/replays/{self.rid}/versions/1')[1]['chapters'][0]['summary'], '人工编辑')

    def test_api_validates_wrong_payload_unknown_ids_and_cross_origin(self):
        self.assertEqual(self.request('/api/replays', [], 'POST')[0], 400)
        self.assertEqual(self.request('/api/replays', payload(), 'POST', {'Origin': 'https://evil.example'})[0], 400)
        self.assertEqual(self.request('/api/catalog', headers={'Host': 'evil.example'})[0], 403)
        self.assertEqual(self.request('/api/replays/' + 'f' * 24)[0], 404)
        self.assertEqual(self.request(f'/api/replays/{self.rid}/jobs', {'provider': 'ai'}, 'POST')[0], 400)
        self.assertEqual(self.request(f'/api/replays/{self.rid}/tasks', {'confirmed': False}, 'POST')[0], 400)
        self.assertEqual(self.request('/api/tasks/' + 'f' * 24, {'done': 'yes'}, 'PATCH')[0], 400)
        self.assertEqual(self.request('/api/courses', {'id': 'other', 'name': '课程'}, 'POST')[0], 201)
        self.assertEqual(self.request('/api/replays')[0], 200)


class LongSubtitleTests(RepositoryFixture):
    @staticmethod
    def cues(count, text):
        return [dict(id=f'c{i:05d}', text=text, start=i, end=i + 0.5) for i in range(1, count + 1)]

    @staticmethod
    def answer(*ids):
        chapter = dict(title='要点', summary='合并后的知识点', cueIds=ids)
        return {'choices': [{'message': {'content': json.dumps({'chapters': [chapter]})}}]}

    def test_compact_native_input_preserves_every_id_and_escaped_text(self):
        provider = NativeSummary('claude-cogai', 'unused')
        cues = self.cues(1458, '知识点、公式、单位和实际应用举例。\n"例"')
        with patch.object(provider, '_request', return_value=self.answer('c01458')) as request:
            result = provider.summarize({'cues': cues})
        request.assert_called_once()
        source = request.call_args.args[1]['messages'][1]['content']
        self.assertLessEqual(len(source), 60000)
        self.assertEqual(list(json.loads(source).items()), [(c['id'], c['text']) for c in cues])
        self.assertEqual(validate_summary(result, cues)['chapters'][0]['start'], 1458)

    def test_boundary_and_batches_include_all_text_and_resolve_original_times(self):
        provider = OpenAICompatibleSummarizer('http://localhost/v1', 'k', 'm')
        cues = self.cues(6, '字' * 9987)
        cues[-1]['text'] += '余' * 5
        with patch.object(provider, '_request', return_value=self.answer('c00001')) as request:
            provider.summarize({'cues': cues})
        self.assertEqual(len(request.call_args.args[1]['messages'][1]['content']), 60000)
        cues[-1]['text'] += '字'
        replies = [self.answer('c00001'), self.answer('c00006'), self.answer('c00001', 'c00006')]
        with patch.object(provider, '_request', side_effect=replies) as request:
            result = provider.summarize({'cues': cues})
        sources = [call.args[1]['messages'][1]['content'] for call in request.call_args_list]
        self.assertTrue(all(len(source) <= 60000 for source in sources))
        first, second, merged = map(json.loads, sources)
        self.assertEqual([*first.items(), *second.items()], [(c['id'], c['text']) for c in cues])
        self.assertEqual([c['cueIds'] for c in merged], [['c00001'], ['c00006']])
        self.assertNotIn('citations', merged[0])
        saved = validate_summary(result, cues)['chapters'][0]
        self.assertEqual(saved['citations'], [cues[0], cues[-1]])

    def test_reject_cross_batch_and_unseen_final_citations(self):
        provider = NativeSummary('codex', 'unused')
        cues = self.cues(7, '文' * 10000)
        for replies in ([self.answer('c00007')],
                        [self.answer('c00001'), self.answer('c00007'), self.answer('c00002')]):
            with patch.object(provider, '_request', side_effect=replies), self.assertRaises(ValidationError):
                provider.summarize({'cues': cues})

    def test_combined_sources_keep_record_ids_and_attach_courseware_only_at_the_end(self):
        provider = OpenAICompatibleSummarizer('http://localhost/v1', 'k', 'm')
        cues = self.cues(7, '文' * 10000)
        for cue in cues:
            cue['sourceReplayId'] = 'first' if cue['start'] < 5 else 'second'
        replay = dict(cues=cues, sourceRecords=[{'id': 'first'}, {'id': 'second'}],
                      _material=dict(filename='sample.pdf', mediaType='application/pdf', data=b'example'))
        replies = [self.answer('c00001'), self.answer('c00007'), self.answer('c00001', 'c00007')]
        with patch.object(provider, '_request', side_effect=replies) as request:
            result = provider.summarize(replay)
        first, second, final = [call.args[1]['messages'][1]['content'] for call in request.call_args_list]
        rows = json.loads(first) + json.loads(second)
        self.assertEqual([(r['record'], r['start']) for r in rows], [(c['sourceReplayId'], c['start']) for c in cues])
        self.assertEqual(sum(p['type'] == 'file' for p in final), 1)
        self.assertEqual(validate_summary(result, cues)['chapters'][0]['citations'], [cues[0], cues[-1]])

    def test_oversized_drafts_stop_without_looping(self):
        provider = NativeSummary('codex', 'unused')
        cues = self.cues(7, '文' * 10000)
        def large_reply(path, body):
            key = next(iter(json.loads(body['messages'][1]['content'])))
            chapters = [dict(title=str(i), summary=str(i) * 5000, cueIds=[key]) for i in range(8)]
            return {'choices': [{'message': {'content': json.dumps({'chapters': chapters})}}]}
        with patch.object(provider, '_request', side_effect=large_reply) as request, self.assertRaises(GenerationError) as error:
            provider.summarize({'cues': cues})
        self.assertEqual(error.exception.code, 'AI_INPUT_LIMIT')
        self.assertEqual(request.call_count, 2)

    def test_partial_failure_preserves_version_and_retry_stores_only_final_result(self):
        content = '\n\n'.join(f'{i}\n00:00:0{i},000 --> 00:00:0{i},500\n' + '文' * 10000 for i in range(1, 8))
        rid = self.repo.import_replay(USER, payload(content=content))['id']
        initial = {'chapters': [{'title': '旧标题', 'summary': '旧摘要', 'cueIds': ['c00001']}]}
        self.repo.save_result(USER, rid, initial, 'ai')
        provider = OpenAICompatibleSummarizer('http://localhost/v1', 'k', 'm')
        service = ReplayService(self.repo, ai=provider)
        self.addCleanup(service.close)
        replies = [self.answer('c00001'), GenerationError('AI_TIMEOUT', '超时'),
                   self.answer('c00001'), self.answer('c00007'), self.answer('c00001', 'c00007')]
        with patch.object(provider, '_request', side_effect=replies):
            failed = wait_job(self.repo, service.submit(USER, rid, 'ai')['id'])
            self.assertEqual(failed['errorCode'], 'AI_TIMEOUT')
            self.assertEqual(self.repo.get(USER, rid)['result']['version'], 1)
            succeeded = wait_job(self.repo, service.submit(USER, rid, 'ai')['id'])
            self.assertEqual(succeeded['status'], 'succeeded')
        saved = self.repo.get(USER, rid)
        self.assertEqual(saved['result']['version'], 2)
        self.assertEqual(len(saved['cues']), 7)
        self.assertEqual(saved['result']['chapters'][0]['cueIds'], ['c00001', 'c00007'])


class ModelAdapterTests(unittest.TestCase):
    def mock_server(self, status=200, content=None, delay=0):
        captured = []
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                captured.append({'path': self.path, 'body': json.loads(self.rfile.read(int(self.headers['Content-Length'])))})
                time.sleep(delay)
                body = json.dumps(content).encode()
                self.send_response(status)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                try: self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass
            def log_message(self, *args): pass
        http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        return f'http://127.0.0.1:{http.server_port}/v1', captured

    def test_protocol_request_and_valid_json_response(self):
        value = {'chapters': [{'title': '要点', 'summary': '课堂内容', 'cueIds': ['c00001']}]}
        url, captured = self.mock_server(content={'choices': [{'message': {'content': json.dumps(value)}}]})
        result = OpenAICompatibleSummarizer(url, 'test-key', 'test-model').summarize(parse_replay(payload()))
        self.assertEqual(result, value)
        self.assertEqual(captured[0]['path'], '/v1/chat/completions')
        self.assertEqual(captured[0]['body']['model'], 'test-model')
        self.assertIn('c00001', captured[0]['body']['messages'][1]['content'])

    def test_http_errors_are_sanitized_and_not_automatically_retried(self):
        url, captured = self.mock_server(status=429, content={'error': 'SECRET'})
        with self.assertRaises(GenerationError) as error:
            OpenAICompatibleSummarizer(url, 'test-key', 'test-model').summarize(parse_replay(payload()))
        self.assertEqual(error.exception.code, 'AI_HTTP_ERROR')
        self.assertNotIn('SECRET', str(error.exception))
        self.assertEqual(len(captured), 1)

    def test_invalid_json_and_timeout_have_explicit_failure(self):
        url, _ = self.mock_server(content={'choices': [{'message': {'content': 'not json'}}]})
        with self.assertRaises(GenerationError) as invalid:
            OpenAICompatibleSummarizer(url, 'key', 'model').summarize(parse_replay(payload()))
        self.assertEqual(invalid.exception.code, 'AI_INVALID_OUTPUT')
        url, _ = self.mock_server(delay=1.2)
        with self.assertRaises(GenerationError) as timeout:
            OpenAICompatibleSummarizer(url, 'key', 'model', timeout=1).summarize(parse_replay(payload()))
        self.assertEqual(timeout.exception.code, 'AI_TIMEOUT')

    def test_config_and_length_limit(self):
        with patch.dict('os.environ', {}, clear=True): self.assertIsNone(OpenAICompatibleSummarizer.from_environment())
        with patch.dict('os.environ', {'KEJI_AI_BASE_URL': 'http://remote.example/v1', 'KEJI_AI_API_KEY': 'x', 'KEJI_AI_MODEL': 'm'}, clear=True):
            with self.assertRaises(ValueError): OpenAICompatibleSummarizer.from_environment()
        replay = parse_replay(payload())
        replay['cues'] = [{'id': 'c00001', 'text': 'a' * 60001}]
        with self.assertRaises(GenerationError) as error: OpenAICompatibleSummarizer('http://localhost/v1', 'k', 'm').summarize(replay)
        self.assertEqual(error.exception.code, 'AI_INPUT_LIMIT')

    def test_prompt_sends_the_whole_courseware_file_and_page_ids_must_exist(self):
        pdf = b'%PDF-1.1\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n3 0 obj << /Type /Page /Parent 2 0 R >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF'
        content = '1\n00:00:01,000 --> 00:00:02,000\n回归测试要覆盖修改点\n'
        replay = parse_replay(payload(content=content))
        replay['_material'] = {'filename': 'notes.pdf', 'mediaType': 'application/pdf', 'data': pdf, 'pageCount': 1}
        replay['_pages'] = [{'id': 'p1', 'page': 1, 'fileId': 'a' * 24, 'recordId': 'b' * 24, 'filename': 'notes.pdf'}]
        value = {'chapters': [{'title': '回归测试', 'summary': '回归测试要覆盖修改点。', 'cueIds': ['c00001'], 'pageIds': ['p1']}]}
        url, captured = self.mock_server(content={'choices': [{'message': {'content': json.dumps(value)}}]})
        result = OpenAICompatibleSummarizer(url, 'k', 'm').summarize(replay)
        prompt = captured[0]['body']['messages'][0]['content']
        for phrase in ('第一步', '第二步', '第三步', '字幕指出', '讲者提到', '课件写道'):
            self.assertIn(phrase, prompt)
        parts = captured[0]['body']['messages'][1]['content']
        attached = next(part for part in parts if part['type'] == 'file')
        self.assertEqual(attached['file']['filename'], 'notes.pdf')
        self.assertIn(base64.b64encode(pdf).decode(), attached['file']['file_data'])
        self.assertNotIn('回归测试要覆盖修改点', attached['file']['file_data'])
        saved = validate_summary(result, replay['cues'], pages=replay['_pages'])
        chapter = saved['chapters'][0]
        self.assertEqual(chapter['pages'], replay['_pages'])
        self.assertNotIn('字幕指出', chapter['title'] + chapter['summary'])
        self.assertIn('回归测试', chapter['summary'])
        with self.assertRaises(ValidationError):
            validate_summary({'chapters': [dict(value['chapters'][0], pageIds=['p9'])]}, replay['cues'], pages=replay['_pages'])
        with self.assertRaises(ValidationError) as missing_pages:
            validate_summary({'chapters': [dict(value['chapters'][0], pageIds=[])]}, replay['cues'], pages=replay['_pages'])
        self.assertIn('课件页', str(missing_pages.exception))

    def test_aliyun_courseware_is_uploaded_and_cited_by_file_id(self):
        from server.summarizers import uses_document_reference
        self.assertTrue(uses_document_reference('https://demo.cn-beijing.maas.aliyuncs.com/compatible-mode/v1', 'qwen-long'))
        self.assertTrue(uses_document_reference('https://dashscope.aliyuncs.com/compatible-mode/v1', 'qwen-doc-turbo'))
        self.assertFalse(uses_document_reference('https://demo.cn-beijing.maas.aliyuncs.com/compatible-mode/v1', 'qwen-max'))
        self.assertFalse(uses_document_reference('http://127.0.0.1:9/v1', 'qwen-long'))
        pdf = b'%PDF-1.1 courseware'
        content = '1\n00:00:01,000 --> 00:00:02,000\n回归测试要覆盖修改点\n'
        replay = parse_replay(payload(content=content))
        replay['_material'] = {'filename': '敏捷.pdf', 'mediaType': 'application/pdf', 'data': pdf, 'pageCount': 1}
        replay['_pages'] = [{'id': 'p1', 'page': 1, 'fileId': 'a' * 24, 'recordId': 'b' * 24, 'filename': '敏捷.pdf'}]
        value = {'chapters': [{'title': '回归测试', 'summary': '回归测试要覆盖修改点。', 'cueIds': ['c00001'], 'pageIds': ['p1']}]}
        captured = []
        class Handler(BaseHTTPRequestHandler):
            def _send(self, payload_body):
                raw = json.dumps(payload_body).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            def do_POST(self):
                raw = self.rfile.read(int(self.headers['Content-Length']))
                if self.path.endswith('/files'):
                    captured.append({'path': self.path, 'raw': raw, 'type': self.headers['Content-Type']})
                    self._send({'id': 'file-fe-test', 'status': 'processing'})
                else:
                    captured.append({'path': self.path, 'body': json.loads(raw)})
                    self._send({'choices': [{'message': {'content': json.dumps(value)}}]})
            def do_GET(self):
                captured.append({'path': self.path})
                self._send({'id': 'file-fe-test', 'status': 'processed'})
            def do_DELETE(self):
                captured.append({'path': self.path, 'deleted': True})
                self._send({'id': 'file-fe-test', 'deleted': True})
            def log_message(self, *args):
                pass
        http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        url = f'http://127.0.0.1:{http.server_port}/v1'
        with patch('server.summarizers.uses_document_reference', return_value=True), patch('server.summarizers.time.sleep'):
            result = OpenAICompatibleSummarizer(url, 'k', 'qwen-long').summarize(replay)
        self.assertEqual(result, value)
        upload = next(item for item in captured if item['path'].endswith('/files') and 'raw' in item)
        self.assertIn(b'file-extract', upload['raw'])
        self.assertIn(pdf, upload['raw'])
        self.assertIn(b"filename*=UTF-8''", upload['raw'])
        self.assertTrue(upload['type'].startswith('multipart/form-data'))
        self.assertIn({'path': '/v1/files/file-fe-test'}, captured)
        chat = next(item['body'] for item in captured if item['path'] == '/v1/chat/completions')
        messages = chat['messages']
        self.assertEqual(messages[1]['content'], 'fileid://file-fe-test')
        self.assertIn('回归测试要覆盖修改点', messages[0]['content'])
        self.assertIsInstance(messages[2]['content'], str)
        self.assertNotIn(base64.b64encode(pdf).decode(), json.dumps(chat))
        self.assertTrue(any(item.get('deleted') for item in captured))
        replay['cues'][0]['text'] = '回归测试' + ('甲' * 7000)
        before = len(captured)
        with patch('server.summarizers.uses_document_reference', return_value=True), patch('server.summarizers.time.sleep'):
            OpenAICompatibleSummarizer(url, 'k', 'qwen-long').summarize(replay)
        fresh = captured[before:]
        uploads = [item for item in fresh if item['path'].endswith('/files') and 'raw' in item]
        self.assertEqual(len(uploads), 2)
        self.assertIn('甲'.encode() * 100, uploads[1]['raw'])
        long_chat = next(item['body'] for item in fresh if item['path'] == '/v1/chat/completions')
        self.assertEqual([item['content'] for item in long_chat['messages'] if str(item['content']).startswith('fileid://')],
                         ['fileid://file-fe-test', 'fileid://file-fe-test'])
        self.assertNotIn('甲' * 100, json.dumps(long_chat))
        replay['cues'][0]['text'] = '回归测试要覆盖修改点'
        replay['_frames'] = {'f00001': b'\xff\xd8\xff'}
        with patch('server.summarizers.uses_document_reference', return_value=True):
            with self.assertRaises(GenerationError) as error:
                OpenAICompatibleSummarizer('http://127.0.0.1:9/v1', 'k', 'qwen-long').summarize(replay)
        self.assertIn('画面', str(error.exception))

class AccountIsolationTests(RepositoryFixture):
    def test_replays_versions_jobs_and_tasks_never_cross_accounts(self):
        self.courses.create_course(OTHER, {'id': 'se', 'name': '软件工程'})
        theirs = self.repo.import_replay(OTHER, payload(content=SRT.replace('需求描述', '只有他有')))['id']
        self.assertEqual([r['id'] for r in self.repo.list(USER)], [self.rid])
        self.assertEqual([r['id'] for r in self.repo.list(OTHER)], [theirs])
        confirm = {'confirmed': True, 'version': 1, 'chapterIds': ['p1']}
        for read in (lambda: self.repo.get(USER, theirs), lambda: self.repo.frame(USER, theirs, 'f00001'),
                     lambda: self.repo.version(USER, theirs, 1), lambda: self.repo.create_job(USER, theirs, 'local', 25),
                     lambda: self.repo.merge(USER, {'replayIds': [self.rid, theirs], 'courseId': 'se'}),
                     lambda: self.repo.confirm_task(USER, theirs, confirm)):
            with self.assertRaises(KeyError):
                read()
        self.summarized()
        task = self.repo.confirm_task(USER, self.rid, confirm)
        self.repo.set_task_done(USER, task['id'], True)
        self.assertEqual(self.repo.tasks(OTHER), [])
        with self.assertRaises(KeyError):
            self.repo.set_task_done(OTHER, task['id'], True)
        with self.assertRaises(KeyError):
            self.repo.confirm_task(OTHER, self.rid, confirm)
        job = self.repo.create_job(OTHER, theirs, 'local', 25)[0]
        with self.assertRaises(KeyError):
            self.repo.job(USER, job['id'])
        self.assertEqual(self.repo.job(OTHER, job['id'])['status'], 'queued')
        self.assertIsNone(self.repo.get(USER, self.rid)['job'])
        self.assertEqual(self.repo.get(USER, self.rid)['taskId'], task['id'])
        self.assertIsNone(self.repo.get(OTHER, theirs)['taskId'])

    def test_same_subtitle_keeps_one_id_but_one_row_per_account(self):
        self.courses.create_course(OTHER, {'id': 'se', 'name': '另一门同编号的课'})
        same = self.repo.import_replay(OTHER, payload())['id']
        self.assertEqual(same, self.rid)
        self.assertTrue(self.repo.import_replay(OTHER, payload())['duplicate'])
        self.summarized()
        saved = self.repo.save_result(OTHER, same, ExtractiveSummarizer().summarize(self.repo.get(OTHER, same)), 'local')
        self.assertEqual((self.repo.get(USER, self.rid)['result']['version'], saved['version']), (1, 1))
        mine = self.repo.confirm_task(USER, self.rid, {'confirmed': True, 'version': 1, 'chapterIds': ['p1']})
        chapter = self.repo.get(OTHER, same)['result']['chapters'][0]['id']
        his = self.repo.confirm_task(OTHER, same, {'confirmed': True, 'version': 1, 'chapterIds': [chapter]})
        self.assertEqual(his['id'], mine['id'])
        self.repo.set_task_done(USER, mine['id'], True)
        self.assertEqual([t['done'] for t in self.repo.tasks(USER)], [True])
        self.assertEqual([t['done'] for t in self.repo.tasks(OTHER)], [False])
        self.assertEqual([r['id'] for r in self.repo.list(USER)], [self.rid])
        self.assertEqual([r['id'] for r in self.repo.list(OTHER)], [same])
