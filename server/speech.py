"""Turn lecture audio into timestamped subtitles with local SenseVoice."""
from array import array
import io
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import unicodedata
import wave

from server.domain import ValidationError
ROOT = Path(__file__).resolve().parents[1]
SAMPLE_RATE = 16000
MAX_WAV_SECONDS = 60
WINDOW_SECONDS = 30
MAX_WAV_BYTES = SAMPLE_RATE * 2 * MAX_WAV_SECONDS + 4096
MAX_MEDIA_BYTES = 2 * 1024 * 1024 * 1024
_LANGUAGES = {'auto', 'zh', 'en', 'ja', 'ko'}
_BREAKS = set('。！？!?；;')
_MARKERS = {'[blank_audio]', '[silence]', '(silence)', '[music]', '(music)'}
_COMMAND_LIMIT = 20000
# sherpa-onnx batches all WAV arguments into one tensor. A full lecture can
# crash the native CTC decoder even when its command line fits the OS limit.
_MAX_WINDOWS = 8


class SpeechUnavailable(Exception):
    pass


def _audible(pcm):
    samples = array('h')
    samples.frombytes(pcm)
    if sys.byteorder != 'little':
        samples.byteswap()
    return any(abs(sample) > 2 for sample in samples)


def _write_wav(path, pcm):
    with wave.open(str(path), 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm)


def _batches(rows):
    groups, current, size = [], [], 0
    for name, origin, duration in rows:
        extra = len(name) + 1
        if current and (len(current) >= _MAX_WINDOWS or size + extra > _COMMAND_LIMIT
                        or duration != current[0][2]):
            groups.append(current)
            current, size = [], 0
        current.append((name, origin, duration))
        size += extra
    if current:
        groups.append(current)
    return groups


def _has_content(value):
    return any(unicodedata.category(c)[0] in 'LNS' for c in value)


def _cues(payload, origin, duration):
    event = str(payload.get('event') or '').upper()
    if 'NOSPEECH' in event or 'SILENCE' in event:
        return []
    tokens = payload.get('tokens') or []
    times = payload.get('timestamps') or []
    if not isinstance(tokens, list) or not isinstance(times, list) or len(tokens) != len(times) or not tokens:
        text = str(payload.get('text') or '').strip()
        if not _has_content(text) or text.lower() in _MARKERS:
            return []
        return [{'start': round(origin, 3), 'end': round(origin + duration, 3), 'text': text}]
    cues, pending, times_of = [], [], []

    def flush():
        if not times_of:
            return
        spoken = ''.join(token for token, _stamp in pending).strip()
        start, last = times_of[0], times_of[-1]
        pending.clear()
        times_of.clear()
        if not _has_content(spoken) or spoken.lower() in _MARKERS:
            return
        end = min(duration, max(last + 0.3, start + 0.2))
        if end > start:
            begin, finish = round(origin + start, 3), round(origin + end, 3)
            if cues and cues[-1]['start'] == begin:
                cues[-1]['text'] += spoken
                cues[-1]['end'] = max(cues[-1]['end'], finish)
            elif finish > begin:
                # Do not let the trailing 300 ms pad obscure the next caption.
                if cues and cues[-1]['start'] < begin:
                    cues[-1]['end'] = min(cues[-1]['end'], begin)
                cues.append({'start': begin, 'end': finish, 'text': spoken})

    previous = None
    for token, stamp in zip(tokens, times):
        if isinstance(stamp, bool) or not isinstance(stamp, (int, float)):
            continue
        token = str(token)
        if token.startswith('<|') and token.endswith('|>'):
            continue
        stamp = float(stamp)
        if previous is not None and stamp - previous >= 0.8:
            flush()
        pending.append((token, stamp))
        times_of.append(stamp)
        previous = stamp
        spoken = ''.join(item for item, _stamp in pending).strip()
        boundary = bool(token.strip()) and token.strip()[-1] in _BREAKS
        if boundary or len(spoken) >= 36 or stamp - times_of[0] >= 8:
            flush()
    flush()
    return cues


class LocalSpeech:
    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.slot = threading.BoundedSemaphore(1)
        self.media_lock = threading.Lock()
        self.media = {}

    def _pick(self, env_key, names):
        configured = os.environ.get(env_key, '').strip()
        if configured:
            path = Path(configured)
            return path.resolve() if path.is_file() else None
        for folder in (self.root / 'speech', self.root / '.tools' / 'speech'):
            for name in names:
                candidate = folder / name
                if candidate.is_file():
                    return candidate.resolve()
        if env_key == 'KEJI_SENSEVOICE_CLI':
            for name in names:
                located = shutil.which(name)
                if located:
                    return Path(located).resolve()
        return None

    def paths(self):
        exe = 'sherpa-onnx-offline.exe' if os.name == 'nt' else 'sherpa-onnx-offline'
        cli = self._pick('KEJI_SENSEVOICE_CLI', (exe, 'sherpa-onnx-offline'))
        model = self._pick('KEJI_SENSEVOICE_MODEL', ('model.int8.onnx',))
        tokens = self._pick('KEJI_SENSEVOICE_TOKENS', ('tokens.txt',))
        return cli, model, tokens

    def status(self):
        cli, model, tokens = self.paths()
        return {'ready': bool(cli and model and tokens), 'engine': 'sensevoice', 'windowSeconds': WINDOW_SECONDS}

    def _require(self):
        cli, model, tokens = self.paths()
        if not cli or not model or not tokens:
            raise SpeechUnavailable('本机语音组件未就绪。请运行 python tools/prepare_speech.py，或使用带语音组件的运行包。')
        return cli, model, tokens

    def _hold(self):
        if not self.slot.acquire(blocking=False):
            raise SpeechUnavailable('本机正在识别另一段语音，请稍后重试。')

    def _inspect(self, raw):
        try:
            with wave.open(io.BytesIO(raw), 'rb') as wav:
                count = wav.getnframes()
                if ((wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) !=
                        (1, 2, SAMPLE_RATE, 'NONE') or not 0 < count <= SAMPLE_RATE * MAX_WAV_SECONDS):
                    raise ValidationError('音频须为不超过 60 秒的 16 kHz 单声道 PCM')
                pcm = wav.readframes(count)
                if len(pcm) != count * 2:
                    raise ValidationError('音频数据不完整')
        except ValidationError:
            raise
        except (wave.Error, EOFError, ValueError) as error:
            raise ValidationError('无法读取 PCM 音频') from error
        return pcm

    def transcribe(self, raw, language):
        if language not in _LANGUAGES:
            raise ValidationError('不支持所选语音语言')
        pcm = self._inspect(raw)
        if not _audible(pcm):
            return []
        self._require()
        self._hold()
        try:
            runtime = self.root / '.runtime'
            runtime.mkdir(exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='speech-', dir=runtime) as work:
                audio = Path(work, 'audio.wav')
                audio.write_bytes(raw)
                return self._transcribe_span(audio, 0, None, language, Path(work))
        finally:
            self.slot.release()

    def _payloads(self, completed, count):
        if completed.returncode:
            raise SpeechUnavailable('本机语音引擎没有完成识别，请检查模型和引擎版本。')
        text = completed.stdout.decode('utf-8', errors='replace')
        if '{' not in text:
            text = completed.stderr.decode('utf-8', errors='replace')
        payloads = []
        for line in text.splitlines():
            line = line.strip()
            if not (line.startswith('{') and line.endswith('}')):
                continue
            try:
                payloads.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        if len(payloads) != count:
            raise SpeechUnavailable('本机语音引擎没有完成识别，请检查模型和引擎版本。')
        return payloads

    def _run(self, work, rows, language):
        cli, model, tokens = self.paths()
        threads = min(8, os.cpu_count() or 4)
        cues = []
        for group in _batches(rows):
            names = [name for name, _origin, _duration in group]
            args = [str(cli), f'--tokens={tokens}', f'--sense-voice-model={model}', '--sense-voice-use-itn=1',
                    f'--sense-voice-language={language}', f'--num-threads={threads}', '--debug=0', *names]
            span = sum(duration for _name, _origin, duration in group)
            try:
                completed = subprocess.run(
                    args, cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    timeout=max(180, int(span * 0.5) + 90), check=False,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            except (subprocess.TimeoutExpired, OSError) as error:
                raise SpeechUnavailable('本机语音引擎超时或未能启动，请检查安装或缩短选段。') from error
            for payload, (_name, origin, duration) in zip(self._payloads(completed, len(group)), group):
                cues.extend(_cues(payload, origin, duration))
        return cues

    def _transcribe_span(self, audio, start, end, language, work=None):
        if isinstance(start, bool) or not isinstance(start, (int, float)) or start < 0:
            raise ValidationError('请提供有效的音轨起点')
        if end is not None and (isinstance(end, bool) or not isinstance(end, (int, float)) or end <= start):
            raise ValidationError('请提供有效的音轨起点')
        with wave.open(str(audio), 'rb') as wav:
            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) != (1, 2, SAMPLE_RATE, 'NONE'):
                raise ValidationError('提取出的音轨格式不正确')
            total = wav.getnframes() / SAMPLE_RATE
            if end is None:
                end = total
            if start >= total or start >= end:
                raise ValidationError('选段内没有可识别的音轨，请检查起止时间。')
            end = min(float(end), total)
            own_dir = work is None
            if own_dir:
                runtime = self.root / '.runtime'
                runtime.mkdir(exist_ok=True)
                work = Path(tempfile.mkdtemp(prefix='speech-', dir=runtime))
            try:
                rows = []
                frame, stop, index = int(start * SAMPLE_RATE), int(end * SAMPLE_RATE), 0
                wav.setpos(frame)
                while frame < stop:
                    count = min(SAMPLE_RATE * WINDOW_SECONDS, stop - frame)
                    pcm = wav.readframes(count)
                    if len(pcm) != count * 2:
                        raise ValidationError('音频数据不完整')
                    if _audible(pcm):
                        name = f'w{index:04d}.wav'
                        _write_wav(work / name, pcm)
                        rows.append((name, frame / SAMPLE_RATE, count / SAMPLE_RATE))
                    frame += count
                    index += 1
                if not rows:
                    return []
                return self._run(work, rows, language)
            finally:
                if own_dir:
                    shutil.rmtree(work, ignore_errors=True)

    def ffmpeg(self):
        """Prefer the copy prepared with the speech engine, then an explicit path, then PATH."""
        name = 'ffmpeg.exe' if os.name == 'nt' else 'ffmpeg'
        roots = (self.root / 'speech', self.root / '.tools' / 'speech')
        configured = os.environ.get('KEJI_FFMPEG', '').strip()
        candidates = [*(Path(folder) / name for folder in roots), *([Path(configured)] if configured else [])]
        located = shutil.which(name) or shutil.which('ffmpeg')
        if located:
            candidates.append(Path(located))
        for candidate in candidates:
            if candidate.is_file():
                return candidate.resolve()
        return None

    def prepare_media(self, source):
        """Extract a lecture file's audio with ffmpeg. Browser decoders reject long H.264+AAC MP4s."""
        ffmpeg = self.ffmpeg()
        if ffmpeg is None:
            raise SpeechUnavailable('无法读取这种视频的音轨。请运行 python tools/prepare_speech.py，或安装 ffmpeg 并设置 KEJI_FFMPEG。')
        source = Path(source)
        media_id = secrets.token_hex(16)
        folder = self.root / '.runtime' / 'speech-media' / media_id
        folder.mkdir(parents=True)
        stored = folder / 'source'
        audio = folder / 'audio.wav'
        try:
            shutil.move(source, stored)
            completed = subprocess.run(
                [str(ffmpeg), '-y', '-i', str(stored), '-vn', '-ac', '1', '-ar', str(SAMPLE_RATE),
                 '-c:a', 'pcm_s16le', str(audio)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=900, check=False, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            if completed.returncode or not audio.is_file():
                raise ValidationError('无法读取这个文件的音轨。请确认它带有声音。')
            with wave.open(str(audio), 'rb') as wav:
                if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) != (1, 2, SAMPLE_RATE, 'NONE'):
                    raise ValidationError('提取出的音轨格式不正确')
                duration = wav.getnframes() / SAMPLE_RATE
            if duration <= 0:
                raise ValidationError('无法读取这个文件的音轨。请确认它带有声音。')
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        with self.media_lock:
            self.media[media_id] = folder
        return {'id': media_id, 'duration': duration}

    def transcribe_media(self, media_id, start, end, language):
        if language not in _LANGUAGES:
            raise ValidationError('不支持所选语音语言')
        with self.media_lock:
            folder = self.media.get(media_id)
        if folder is None:
            raise KeyError('音轨不存在或已清理')
        self._require()
        self._hold()
        try:
            return self._transcribe_span(folder / 'audio.wav', start, end, language)
        finally:
            self.slot.release()

    def discard_media(self, media_id):
        with self.media_lock:
            folder = self.media.pop(media_id, None)
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)
