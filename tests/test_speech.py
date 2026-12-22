"""Speech input and the immutable subtitle attachment available to old video records."""
import os
import base64
from contextlib import closing
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import shutil
import subprocess
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import wave

from server.app import handler_for
from server.domain import ValidationError
from server.repository import CourseRepository
from server.replays import ReplayRepository, ReplayService
from server.speech import LocalSpeech, SpeechUnavailable, _cues
from support import current_user, login

USER = 'student-1'


def wav_bytes(frames=16000, rate=16000, sample=32):
    output = io.BytesIO()
    with wave.open(output, 'wb') as wav:
        wav.setparams((1, 2, rate, 0, 'NONE', ''))
        wav.writeframes(sample.to_bytes(2, 'little', signed=True) * frames)
    return output.getvalue()


class SpeechTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.speech = LocalSpeech(self.root)

    def test_audio_format_length_and_language_checks(self):
        for data, lang in [(b'bad', 'zh'), (wav_bytes(rate=8000), 'zh'), (wav_bytes(), 'unknown'),
                           (wav_bytes(0), 'en'), (wav_bytes(960001), 'auto'), (wav_bytes()[:-1], 'zh')]:
            with self.subTest(size=len(data), lang=lang), self.assertRaises(ValidationError):
                self.speech.transcribe(data, lang)

    def test_skip_punctuation_and_stop_caption_at_next_start(self):
        self.assertEqual(_cues({'tokens':['.'], 'timestamps':[29.94]}, 0, 30), [])
        self.assertEqual(_cues({'text':'。……'}, 0, 30), [])
        self.assertEqual(_cues({'text':'AI 2.0'}, 0, 30)[0]['text'], 'AI 2.0')
        rows = _cues({'tokens':['好。','嗯。'], 'timestamps':[1.0,1.1]}, 30, 30)
        self.assertEqual(rows[0]['end'], 31.1)
        self.assertEqual(rows[1]['start'], 31.1)

    def test_two_hour_audio_limits_native_batch_and_preserves_offsets(self):
        rows = [(f'w{i:04d}.wav', i * 30, 30 if i < 239 else 12) for i in range(240)]
        sizes = []
        def recognize(args, **kwargs):
            files = [name for name in args if name.endswith('.wav')]
            sizes.append(len(files))
            return CompletedProcess(args, 0, stdout=b'\n'.join(json.dumps({'text': name}).encode() for name in files))
        with patch.object(self.speech, 'paths', return_value=('cli', 'model', 'tokens')), \
                patch('server.speech.subprocess.run', side_effect=recognize):
            cues = self.speech._run(self.root, rows, 'auto')
        self.assertEqual(sizes, [8] * 29 + [7, 1])
        self.assertEqual([(c['text'], c['start'], c['end']) for c in cues],
                         [(name, origin, origin + duration) for name, origin, duration in rows])

    def test_silent_track_does_not_invent_captions_or_start_the_engine(self):
        with patch('server.speech.subprocess.run') as run:
            self.assertEqual(self.speech.transcribe(wav_bytes(sample=0), 'zh'), [])
            run.assert_not_called()

    def test_unavailable_engine_and_busy_slot(self):
        with patch.object(self.speech, 'paths', return_value=(None, None, None)):
            self.assertFalse(self.speech.status()['ready'])
            with self.assertRaisesRegex(SpeechUnavailable, '未就绪'):
                self.speech.transcribe(wav_bytes(), 'en')
        with patch.object(self.speech, 'paths', return_value=(self.root/'cli', self.root/'model', self.root/'tokens')), self.speech.slot:
            with self.assertRaisesRegex(SpeechUnavailable, '正在识别'):
                self.speech.transcribe(wav_bytes(), 'auto')

    def test_ffmpeg_extracts_a_lecture_mp4_into_slices(self):
        source = self.root / 'lecture.mp4'
        source.write_bytes(b'not-a-real-mp4')
        def extract(args, **kwargs):
            Path(args[-1]).write_bytes(wav_bytes(frames=16000 * 90))
            return CompletedProcess(args, 0)
        with patch.object(self.speech, 'ffmpeg', return_value=self.root / 'ffmpeg'), \
                patch('server.speech.subprocess.run', side_effect=extract):
            prepared = self.speech.prepare_media(source)
        self.assertEqual(prepared['duration'], 90)
        self.assertFalse(source.exists())
        def recognize(args, *, cwd, **kwargs):
            wavs = [arg for arg in args if str(arg).endswith('.wav')]
            self.assertEqual(wavs, ['w0000.wav'])
            self.assertIn('--sense-voice-language=zh', args)
            with wave.open(str(Path(cwd) / wavs[0]), 'rb') as wav:
                self.assertEqual(wav.getnframes(), 16000 * 30)
            body = json.dumps({'event': '<|Speech|>', 'text': '课堂', 'tokens': ['课', '堂'], 'timestamps': [0.0, 0.4]})
            return CompletedProcess(args, 0, stdout=body.encode())
        with patch.object(self.speech, 'paths', return_value=(self.root/'cli', self.root/'model', self.root/'tokens')), \
                patch('server.speech.subprocess.run', side_effect=recognize):
            self.assertEqual(self.speech.transcribe_media(prepared['id'], 60, None, 'zh'),
                             [{'start': 60.0, 'end': 60.7, 'text': '课堂'}])
        self.speech.discard_media(prepared['id'])
        self.assertFalse((self.root / '.runtime' / 'speech-media' / prepared['id']).exists())

    def test_bundled_ffmpeg_is_used_before_path(self):
        name = 'ffmpeg.exe' if os.name == 'nt' else 'ffmpeg'
        bundled = self.root / 'speech' / name
        bundled.parent.mkdir()
        bundled.write_bytes(b'MZ')
        elsewhere = self.root / 'elsewhere' / name
        with patch.dict(os.environ, {'KEJI_FFMPEG': ''}), patch('server.speech.shutil.which', return_value=str(elsewhere)):
            self.assertEqual(self.speech.ffmpeg(), bundled.resolve())

    def test_h264_aac_mp4_is_extracted_without_a_browser(self):
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            self.skipTest('ffmpeg is not on PATH')
        clip = self.root / 'lecture.mp4'
        completed = subprocess.run(
            [ffmpeg, '-y', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=1',
             '-f', 'lavfi', '-i', 'color=c=black:s=160x120:r=10:d=1',
             '-shortest', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(clip)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stderr[-500:])
        prepared = self.speech.prepare_media(clip)
        self.assertGreater(prepared['duration'], 0.5)
        self.assertLess(prepared['duration'], 2.5)
        self.speech.discard_media(prepared['id'])

    def test_missing_ffmpeg_rejects_the_video(self):
        source = self.root / 'lecture.mp4'
        source.write_bytes(b'video')
        with patch.object(self.speech, 'ffmpeg', return_value=None), self.assertRaises(SpeechUnavailable):
            self.speech.prepare_media(source)
        self.assertTrue(source.exists())

    def test_token_timestamps_skip_nonspeech_and_clean_temp(self):
        replies = iter([
            json.dumps({'event': '<|NOSPEECH|>', 'text': '', 'tokens': [], 'timestamps': []}),
            json.dumps({'event': '<|Speech|>', 'text': '听到的原话', 'tokens': ['<|zh|>', '听', '到', '的', '原', '话'],
                        'timestamps': [0.1, 0.25, 0.4, 0.55, 0.7, 0.85]}),
        ])

        def recognize(args, *, cwd, **options):
            self.assertIn('--sense-voice-language=zh', args)
            self.assertTrue(any(str(arg).endswith('.wav') for arg in args))
            self.assertTrue((Path(cwd) / 'audio.wav').is_file())
            return CompletedProcess(args, 0, stdout=next(replies).encode())

        with patch.object(self.speech, 'paths', return_value=(self.root/'cli', self.root/'model', self.root/'tokens')), \
                patch('server.speech.subprocess.run', side_effect=recognize):
            self.assertEqual(self.speech.transcribe(wav_bytes(), 'zh'), [])
            self.assertEqual(self.speech.transcribe(wav_bytes(), 'zh'),
                             [{'start': .25, 'end': 1, 'text': '听到的原话'}])
        self.assertEqual(list((self.root/'.runtime').iterdir()), [])

    def test_engine_failure_releases_slot_and_cleans_temp(self):
        with patch.object(self.speech, 'paths', return_value=(self.root/'cli', self.root/'model', self.root/'tokens')), \
                patch('server.speech.subprocess.run', side_effect=OSError()):
            for _ in range(2):
                with self.assertRaisesRegex(SpeechUnavailable, '未能启动'):
                    self.speech.transcribe(wav_bytes(), 'zh')
        self.assertEqual(list((self.root/'.runtime').iterdir()), [])


class SpeechHttpTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        courses = CourseRepository(Path(folder.name)/'courses.sqlite3')
        self.repo = ReplayRepository(courses)
        service = ReplayService(self.repo)
        self.addCleanup(service.close)
        self.speech = LocalSpeech(folder.name)
        http = ThreadingHTTPServer(('127.0.0.1', 0), handler_for(courses, replay_service=service, speech=self.speech))
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        Thread(target=http.serve_forever, daemon=True).start()
        self.base = 'http://127.0.0.1:' + str(http.server_port)
        self.session = login(self.base)
        # Seed through the repository under the same account the HTTP session belongs to.
        self.user = current_user(self.base, self.session)
        courses.create_course(self.user, {'id': 'demo', 'name': '演示'})

    def call(self, path, data=None, **headers):
        if isinstance(data, dict):
            data = json.dumps(data).encode()
            headers['Content-Type'] = 'application/json'
        headers = {**self.session, **headers}
        try:
            response = urlopen(Request(self.base + path, data, headers), timeout=5)
        except HTTPError as error:
            response = error
        with closing(response):
            return response.status, json.load(response)

    def test_audio_http_guards_and_status(self):
        path = '/api/speech/transcribe?language=zh'
        valid = {'Content-Type': 'audio/wav'}
        with patch.object(self.speech, 'paths', return_value=(None, None, None)):
            self.assertFalse(self.call('/api/speech')[1]['ready'])
            self.assertFalse(self.call('/api/capabilities')[1]['audioTranscription'])
            self.assertEqual(self.call(path, wav_bytes(sample=0), **valid), (200, {'cues': []}))
            self.assertEqual(self.call(path, wav_bytes(), **valid)[0], 503)
            self.assertEqual(self.call(path, b'bad', **valid)[0], 400)
            self.assertEqual(self.call(path, b'bad', **{'Content-Type': 'text/plain'})[0], 400)
            self.assertEqual(self.call(path, wav_bytes(), Origin='https://example.invalid', **valid)[0], 400)

    def test_old_frame_record_attachment_is_atomic_and_repeatable(self):
        jpeg = base64.b64encode(b'\xff\xd8\xff\xdbsource\xff\xd9').decode()
        record = self.repo.import_replay(self.user, {'courseId': 'demo', 'title': '原回放', 'filename': 'old.mp4',
            'sourceKind': 'video', 'durationSeconds': 5, 'frames': [{'time': 2, 'jpeg': jpeg}],
            'sampling': {'mode': 'uniform', 'start': 1, 'end': 3, 'limit': 1}})
        original = record['id']
        path = '/api/replays/' + original + '/captions'
        invalid = {'filename': 'new.srt', 'content': '1\n00:00:03,100 --> 00:00:04,800\n选段外'}
        self.assertEqual(self.call(path, invalid)[0], 400)
        self.assertEqual(len(self.repo.list(self.user)), 1)
        valid = {'filename': 'new.srt', 'content': '1\n00:00:00,800 --> 00:00:02,000\n口述\n\n'
                 '2\n00:00:04,000 --> 00:00:05,000\n选段外'}
        status, attachment = self.call(path, valid)
        self.assertEqual(status, 201)
        self.assertEqual(self.call(path, valid), (200, {'id': attachment['id'], 'duplicate': True}))
        source = self.repo.get(self.user, original)
        self.assertEqual(len(source['cues']), 1)
        self.assertEqual(source['versions'], [])
        mixed = self.repo.get(self.user, attachment['id'])
        self.assertEqual(len(self.repo.list(self.user)), 3)
        self.assertEqual(len(mixed['cues']), 2)
        subtitle = next(c for c in mixed['cues'] if c.get('kind') != 'frame')
        self.assertEqual((subtitle['text'], subtitle['start'], subtitle['end']), ('口述', .8, 2))
        self.assertEqual(self.repo.frame(self.user, mixed['id'], 'f00001'), self.repo.frame(self.user, original, 'f00001'))
        self.assertEqual(self.call('/api/replays/' + mixed['id'] + '/captions', valid)[0], 400)
