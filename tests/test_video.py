import base64
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from server.domain import ValidationError
from server.repository import LEGACY_TABLES, CourseRepository
from server.replays import ConflictError, ReplayRepository, ReplayService
from server.subtitles import parse_replay
from server.summarizers import GenerationError, OpenAICompatibleSummarizer, validate_summary

USER, OTHER = 'student-1', 'student-2'


class VideoReplayTests(unittest.TestCase):
    def setUp(self):
        self.image = b'\xff\xd8\xff\xdbtest\xff\xd9'
        self.frame = {'time': 1.625, 'jpeg': base64.b64encode(self.image).decode()}
        self.body = {'courseId': 'demo', 'title': '演示', 'filename': 'demo.mp4',
                     'sourceKind': 'video', 'durationSeconds': 3, 'frames': [self.frame]}

    def test_invalid_samples(self):
        for frames in ([], [self.frame] * 13, [self.frame] * 2, [dict(self.frame, time=-0.1)],
                       [dict(self.frame, time=3)], [dict(self.frame, jpeg='not-an-image')]):
            with self.subTest(frames=frames), self.assertRaises(ValidationError):
                parse_replay(dict(self.body, frames=frames))

    def test_visual_and_caption_evidence_survives_retry_and_edit(self):
        body = dict(self.body, captionFilename='sample.srt', content='1\n00:00:01,000 --> 00:00:02,000\n一句话')
        with tempfile.TemporaryDirectory() as folder:
            courses = CourseRepository(Path(folder) / 'db.sqlite')
            courses.create_course(USER, {'id': 'demo', 'name': '示例'})
            repo = ReplayRepository(courses)
            service = ReplayService(repo)
            self.addCleanup(service.close)
            key = repo.import_replay(USER, body)['id']
            self.assertTrue(repo.import_replay(USER, body)['duplicate'])
            self.assertNotEqual(key, repo.import_replay(USER, self.body)['id'])
            self.assertEqual(repo.frame(USER, key, 'f00001'), self.image)
            with self.assertRaises(ValidationError):
                service.submit(USER, key, 'local')
            result = {'chapters': [{'title': '演示', 'summary': '观察结果', 'cueIds': ['c00001','f00001']}]}
            provider = OpenAICompatibleSummarizer('http://localhost/v1', '', 'vision')
            replay = repo.get(USER, key)
            self.assertNotIn('_frames', replay)
            replay['_frames'] = {'f00001': self.image}
            with patch.object(provider, '_request', return_value={'choices':[{'message':{'content':json.dumps(result)}}]}) as call:
                self.assertEqual(provider.summarize(replay), result)
            parts = call.call_args.args[1]['messages'][1]['content']
            self.assertIn('一句话', parts[0]['text'])
            self.assertIn('1.625', parts[0]['text'])
            self.assertEqual([p['image_url']['url'] for p in parts if p['type'] == 'image_url'],
                             ['data:image/jpeg;base64,'+self.frame['jpeg']])
            saved = repo.save_result(USER, key, result, 'ai')
            self.assertEqual(saved['chapters'][0]['citations'][1]['start'], 1.625)
            for ids in (['f99999'], ['c00001']):
                with self.assertRaises(ValidationError):
                    repo.save_result(USER, key, {'chapters':[dict(result['chapters'][0], cueIds=ids)]}, 'ai')
            self.assertEqual(len(repo.get(USER, key)['versions']), 1)
            self.assertEqual(repo.tasks(USER), [])

    def test_sampling_range_filters_subtitles_without_retiming_their_evidence(self):
        captions = ('1\n00:00:00,000 --> 00:00:01,000\n范围之前\n\n'
                    '2\n00:00:00,750 --> 00:00:01,500\n跨越起点\n\n'
                    '3\n00:00:02,000 --> 00:00:03,000\n范围之后')
        config = {'mode': 'uniform', 'start': 1, 'end': 2, 'limit': 1}
        body = dict(self.body, sampling=config, content=captions, captionFilename='part.srt')
        replay = parse_replay(body)
        self.assertEqual(replay['sampling'], config)
        self.assertEqual([(cue['id'], cue['start']) for cue in replay['cues']], [('c00002', .75), ('f00001', 1.625)])
        for change in [{'start': -1}, {'start': 2}, {'end': 4}, {'end': 1.625}, {'limit': 25},
                       {'limit': False}, {'mode': 'interval', 'interval': 0}, {'mode': 'interval', 'interval': 1}]:
            with self.subTest(change=change), self.assertRaises(ValidationError):
                parse_replay(dict(body, sampling=dict(config, **change)))
        with self.assertRaisesRegex(ValidationError, '没有重叠字幕'):
            parse_replay(dict(body, content='1\n00:00:00,000 --> 00:00:00,500\n不在选段'))

    def test_frame_cap_and_legacy_import(self):
        frames = [dict(self.frame, time=i) for i in range(24)]
        self.assertEqual(len(parse_replay(dict(self.body, durationSeconds=25, frames=frames))['cues']), 24)
        with self.assertRaises(ValidationError):
            parse_replay(dict(self.body, durationSeconds=26, frames=frames + [dict(self.frame, time=24)]))
        self.assertNotIn('sampling', parse_replay(self.body))

    def test_merge_preserves_originals_and_flattens_nested_repeats(self):
        with tempfile.TemporaryDirectory() as folder:
            courses = CourseRepository(Path(folder) / 'db.sqlite')
            for key in ('demo', 'other'):
                courses.create_course(USER, {'id': key, 'name': key})
            repo = ReplayRepository(courses)
            visual = repo.import_replay(USER, self.body)['id']
            captions = repo.import_replay(USER, {'title': '说明', 'filename': 'a.srt', 'courseId': 'other',
                                           'content': '1\n00:00:01,625 --> 00:00:02,000\n文字证据'})['id']
            def merge(*ids):
                return repo.merge(USER, {'replayIds': list(ids), 'courseId': 'demo'})
            merged = merge(visual, captions)['id']
            self.assertEqual(merge(captions, visual, visual), {'id': merged, 'duplicate': True})
            self.assertEqual(merge(merged, visual), {'id': merged, 'duplicate': True})
            replay = repo.get(USER, merged)
            self.assertEqual({r['id'] for r in replay['sourceRecords']}, {visual, captions})
            self.assertEqual(len(replay['cues']), 2)
            self.assertEqual({cue['start'] for cue in replay['cues']}, {1.625})
            self.assertEqual(repo.model_frames(USER, replay), {'f00001': self.image})
            self.assertEqual(repo.frame(USER, merged, 'f00001'), self.image)
            with self.assertRaises(KeyError):
                repo.frame(USER, merged, 'f99999')
            self.assertEqual(repo.get(USER, visual)['versions'], [])
            with self.assertRaises(ValidationError):
                merge(visual, visual)
            with self.assertRaises(KeyError):
                merge(visual, '0' * 24)
            self.assertEqual(len(repo.list(USER)), 3)

    def test_dedup_merges_equivalent_evidence_and_keeps_distinct_conclusions(self):
        cues = [{'id': 'f00001', 'start': 5, 'end': 5, 'text': '图', 'kind': 'frame'},
                {'id': 'c00001', 'start': 4, 'end': 6, 'text': '字'}]
        entries = [
            {'pointKey': '预览采样', 'title': '取样', 'summary': '预览有两张图。', 'cueIds': ['f00001']},
            {'pointKey': '预览采样', 'title': '画面预览', 'summary': '预览有两张图。可以逐张核对时间。', 'cueIds': ['c00001']},
            {'title': '取样', 'summary': '上限为十二张。', 'cueIds': ['c00001']},
            {'title': '采样上限', 'summary': '上限为十二张', 'cueIds': ['f00001']},
            {'title': '取样', 'summary': '上限为二十四张。', 'cueIds': ['f00001']}]
        result = validate_summary({'chapters': entries}, cues, deduplicate=True)['chapters']
        self.assertEqual(len(result), 3)
        self.assertEqual(result[0]['cueIds'], ['c00001', 'f00001'])
        self.assertEqual(result[0]['summary'], '预览有两张图。\n可以逐张核对时间。')
        self.assertEqual(result[1]['cueIds'], ['c00001', 'f00001'])
        self.assertEqual(result[2]['summary'], '上限为二十四张。')
        invalid = dict(entries[1], cueIds=['f99999'])
        with self.assertRaises(ValidationError):
            validate_summary({'chapters': [entries[0], invalid]}, cues, deduplicate=True)

    def test_selected_sources_only_and_historical_edits_keep_their_scope(self):
        with tempfile.TemporaryDirectory() as folder:
            courses = CourseRepository(Path(folder) / 'db.sqlite')
            courses.create_course(USER, {'id': 'demo', 'name': '示例'})
            repo = ReplayRepository(courses)
            rid = repo.import_replay(USER, dict(self.body, captionFilename='a.srt',
                                         content='1\n00:00:00,000 --> 00:00:02,000\n原文'))['id']
            chapter = {'title': '结论', 'summary': '可复核', 'cueIds': ['c00001']}
            saved = repo.save_result(USER, rid, {'chapters': [chapter]}, 'local', modalities=['subtitle'])
            self.assertEqual(saved['modalities'], ['subtitle'])
            visual = {'chapters': [dict(chapter, cueIds=['f00001'])]}
            with self.assertRaises(ValidationError):
                repo.save_result(USER, rid, visual, 'manual', expected_version=1)
            with self.assertRaises(ValidationError):
                repo.save_result(USER, rid, visual, 'ai', modalities=[])
            repo.save_result(USER, rid, visual, 'ai', modalities=['frame'])
            with self.assertRaises(ConflictError):
                repo.save_result(USER, rid, {'chapters': [chapter]}, 'manual', expected_version=1)
            repo.create_job(USER, rid, 'ai', 10, ['frame'])
            with self.assertRaises(ConflictError):
                repo.create_job(USER, rid, 'ai', 10, ['subtitle'])
            self.assertEqual(repo.version(USER, rid, 1), saved)

    def test_prompt_writes_study_notes_in_all_three_modes(self):
        captions = '1\n00:00:00,000 --> 00:00:02,000\n本段独有的讲解'
        inputs = {
            'subtitle': parse_replay({'courseId': 'demo', 'title': '讲解', 'filename': 'demo.srt', 'content': captions}),
            'frame': parse_replay(self.body),
            'joint': parse_replay(dict(self.body, captionFilename='demo.srt', content=captions)),
        }
        provider = OpenAICompatibleSummarizer('http://localhost/v1', '', 'model')
        for mode, replay in inputs.items():
            with self.subTest(mode=mode), patch.object(provider, '_request', return_value={
                    'choices': [{'message': {'content': '{}'}}]}) as call:
                provider.summarize(replay)
                system, user = call.call_args.args[1]['messages']
                self.assertEqual((system['role'], user['role']), ('system', 'user'))
                prompt = system['content']
                self.assertIn('独立复习', prompt)
                self.assertIn('来源归属只写在引用字段中', prompt)
                self.assertIn('合并重复表述', prompt)
                self.assertIn('预期与实际', prompt)
                self.assertIn('不为凑数拆条', prompt)
                self.assertNotIn('"summary":"观察结果"', prompt)
                self.assertNotIn('本段独有的讲解', prompt)
                self.assertEqual('frameIds' in prompt, mode != 'subtitle')
                self.assertEqual('f00001' in prompt, mode != 'subtitle')
                entries = user['content'] if mode == 'subtitle' else user['content'][0]['text']
                self.assertEqual('本段独有的讲解' in entries, mode != 'frame')

    def test_identical_images_sent_once_with_every_original_id(self):
        replay = parse_replay(dict(self.body, frames=[self.frame, dict(self.frame, time=2)]))
        provider = OpenAICompatibleSummarizer('http://localhost/v1', '', 'vision')
        with patch.object(provider, '_request', return_value={'choices': [{'message': {'content': '{}'}}]}) as call:
            provider.summarize(replay)
        system, user = call.call_args.args[1]['messages']
        self.assertIn('f00001, f00002', system['content'])
        parts = user['content']
        self.assertEqual(sum(p['type'] == 'image_url' for p in parts), 1)
        self.assertIn('f00001, f00002', parts[1]['text'])
        self.assertIn('frameIds', parts[-1]['text'])

    def test_model_frame_field_resolves_only_selected_images_and_keeps_subtitle_only_points(self):
        replay = parse_replay(dict(self.body, captionFilename='demo.srt',
                                   content='1\n00:00:00,000 --> 00:00:02,000\n一次操作'))
        provider = OpenAICompatibleSummarizer('http://localhost/v1', '', 'vision')
        def generate(chapters):
            reply = {'choices': [{'message': {'content': json.dumps({'chapters': chapters})}}]}
            with patch.object(provider, '_request', return_value=reply):
                return provider.summarize(replay)
        point = {'title': '一次操作', 'summary': '操作结果', 'cueIds': ['c00001']}
        notes = generate([dict(point, frameIds=['f00001']), dict(point, frameIds=[]),
                          dict(point, cueIds=[], frameIds=['f00001'])])
        validated = validate_summary(notes, replay['cues'])
        self.assertEqual([p['cueIds'] for p in validated['chapters']],
                         [['c00001', 'f00001'], ['c00001'], ['f00001']])
        for invalid in (['f99999'], ['c00001'], 'f00001', [None]):
            with self.subTest(invalid=invalid), self.assertRaises(GenerationError):
                generate([dict(point, frameIds=invalid)])

    def test_legacy_single_user_tables_are_kept_but_not_read(self):
        # An old single-user database: the tables as they were before accounts, with one course, replay and job.
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'old.sqlite'
            with closing(sqlite3.connect(path)) as db, db:
                db.executescript('''
                    CREATE TABLE courses (id TEXT PRIMARY KEY, name TEXT NOT NULL);
                    CREATE TABLE records (id TEXT PRIMARY KEY, course_id TEXT NOT NULL, kind TEXT NOT NULL,
                        data TEXT NOT NULL, version INTEGER NOT NULL, updated_at TEXT NOT NULL);
                    CREATE TABLE history (record_id TEXT NOT NULL, version INTEGER NOT NULL, data TEXT NOT NULL,
                        recorded_at TEXT NOT NULL, PRIMARY KEY(record_id, version));
                    CREATE TABLE student_state (record_id TEXT PRIMARY KEY, done INTEGER NOT NULL DEFAULT 0);
                    CREATE TABLE course_sync (course_id TEXT PRIMARY KEY, data TEXT NOT NULL);
                    CREATE TABLE imports (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, summary TEXT NOT NULL);
                    CREATE TABLE replays (id TEXT PRIMARY KEY, course_id TEXT NOT NULL, data TEXT NOT NULL,
                        created_at TEXT NOT NULL);
                    CREATE TABLE replay_versions (replay_id TEXT NOT NULL, version INTEGER NOT NULL, data TEXT NOT NULL,
                        provider TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(replay_id, version));
                    CREATE TABLE replay_frames (replay_id TEXT NOT NULL, frame_id TEXT NOT NULL, jpeg BLOB NOT NULL,
                        PRIMARY KEY(replay_id, frame_id));
                    CREATE TABLE replay_jobs (id TEXT PRIMARY KEY, replay_id TEXT NOT NULL, provider TEXT NOT NULL,
                        status TEXT NOT NULL, error TEXT, error_code TEXT, result_version INTEGER,
                        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, modalities TEXT);
                    CREATE UNIQUE INDEX one_active_replay_job ON replay_jobs(replay_id)
                        WHERE status IN ('queued','running');
                    CREATE TABLE learning_tasks (id TEXT PRIMARY KEY, replay_id TEXT NOT NULL UNIQUE,
                        course_id TEXT NOT NULL, data TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL);
                    CREATE TABLE material_files (id TEXT PRIMARY KEY, record_id TEXT NOT NULL, filename TEXT NOT NULL,
                        relative_path TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
                        media_type TEXT NOT NULL, source_url TEXT NOT NULL, page_count INTEGER,
                        pages TEXT NOT NULL, saved_at TEXT NOT NULL, UNIQUE(record_id, sha256));
                ''')
                db.execute("INSERT INTO courses VALUES ('demo', '原课程')")
                db.execute('INSERT INTO replays VALUES (?,?,?,?)', ('a' * 24, 'demo', '{}', '2026-11-19'))
                db.execute('INSERT INTO replay_jobs (id,replay_id,provider,status,created_at,updated_at) VALUES (?,?,?,?,?,?)',
                           ('old', 'a' * 24, 'ai', 'succeeded', '2026-11-19', '2026-11-19'))
                db.execute('INSERT INTO material_files VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                           ('c' * 24, 'a' * 24, '第1讲.pdf', 'demo/' + 'a' * 24 + '/old.pdf', 12, 'd' * 64,
                            'application/pdf', '', 1, '[]', '2026-11-19'))
            courses = CourseRepository(path)
            repo = ReplayRepository(courses)
            self.assertEqual(courses.catalog(USER)['courses'], [])
            self.assertEqual(repo.list(USER), [])
            for read in (lambda: repo.get(USER, 'a' * 24), lambda: repo.job(USER, 'old'),
                         lambda: repo.frame(USER, 'a' * 24, 'f00001'), lambda: repo.version(USER, 'a' * 24, 1)):
                with self.assertRaises(KeyError):
                    read()
            with closing(courses.connect()) as db:
                for name in LEGACY_TABLES:
                    self.assertEqual(db.execute(f'SELECT COUNT(*) FROM legacy_{name}').fetchone()[0],
                                     1 if name in ('courses', 'replays', 'replay_jobs', 'material_files') else 0)
            # New per-account data works next to the kept tables, including the course id the old row used.
            courses.create_course(USER, {'id': 'demo', 'name': '原课程'})
            rid = repo.import_replay(USER, self.body)['id']
            result = validate_summary({'chapters': [{'title': '新标题', 'summary': '新内容', 'cueIds': ['f00001']}]},
                                      repo.get(USER, rid)['cues'])
            self.assertEqual(repo.save_result(USER, rid, result, 'ai')['modalities'], ['frame'])
            self.assertEqual(repo.frame(USER, rid, 'f00001'), self.image)
            self.assertEqual(repo.get(USER, rid)['versions'][0]['version'], 1)

    def test_legacy_rename_stops_with_a_clear_message_when_both_tables_exist(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'clash.sqlite'
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('CREATE TABLE courses (id TEXT PRIMARY KEY, name TEXT NOT NULL)')
                db.execute('CREATE TABLE legacy_courses (id TEXT PRIMARY KEY, name TEXT NOT NULL)')
            with self.assertRaisesRegex(RuntimeError, 'courses 和 legacy_courses 同时存在'):
                CourseRepository(path)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM sqlite_master WHERE name IN ('courses', 'legacy_courses')").fetchone()[0], 2)
