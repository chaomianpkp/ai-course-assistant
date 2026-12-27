"""Prepare verified local SenseVoice files for macOS or Windows x64."""
import hashlib
import os
import platform
import tempfile
from pathlib import Path
import shutil
import tarfile
from urllib.request import Request, urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / '.tools' / 'asr-cache'
TARGET = ROOT / '.tools' / 'speech'
FILES = [
    ('sherpa-onnx-v2.0.3-win-x64-shared-MT-Release-no-tts.tar.bz2',
     'https://github.com/k2-fsa/sherpa-onnx/releases/download/v2.0.3/sherpa-onnx-v2.0.3-win-x64-shared-MT-Release-no-tts.tar.bz2',
     'e1536db1fcd1dde829f3cf26dfdbf60909aee6984983f6cd16b03b1352ac43fc'),
    ('sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2',
     'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2',
     '7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e'),
    ('sherpa-onnx-LICENSE.txt', 'https://raw.githubusercontent.com/k2-fsa/sherpa-onnx/v2.0.3/LICENSE',
     'cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30'),
    ('sensevoice-LICENSE.txt', 'https://raw.githubusercontent.com/FunAudioLLM/SenseVoice/main/LICENSE',
     '4bc3bffe14ebe38cc67309991e04f92866835eac1c5e2e1abd37163f67c6de5f'),
    ('ffmpeg-7.1.1-essentials_build.zip',
     'https://github.com/GyanD/codexffmpeg/releases/download/7.1.1/ffmpeg-7.1.1-essentials_build.zip',
     '04861d3339c5ebe38b56c19a15cf2c0cc97f5de4fa8910e4d47e5e6404e4a2d4'),
]
MAC_DIGESTS = {
    'arm64': 'c2aaad5c0612b0f4914018193bd11da83f51a17f8b6d1c9a36538a34d327b65d',
    'x64': '0139a648682df7ad08ff947af194c5495a0b2db85a2a409f8625c813a8b05eb3',
}


def artifacts(system, machine):
    arch = {'amd64': 'x64', 'x86_64': 'x64', 'aarch64': 'arm64'}.get(machine.lower(), machine.lower())
    if system == 'Windows' and arch == 'x64':
        return FILES
    if system == 'Darwin' and arch in MAC_DIGESTS:
        name = f'sherpa-onnx-v2.0.3-osx-{arch}-static-no-tts.tar.bz2'
        url = f'https://github.com/k2-fsa/sherpa-onnx/releases/download/v2.0.3/{name}'
        return [(name, url, MAC_DIGESTS[arch]), *FILES[1:4]]
    raise SystemExit(f'Unsupported platform: {system} {machine}. Use Windows x64 or macOS arm64/x86_64.')


OBSOLETE = (
    'whisper-cli.exe', 'whisper.dll', 'ggml-base-q5_1.bin',
    'whisper-cpp-LICENSE.txt', 'ggml-LICENSE.txt', 'whisper-model-LICENSE.txt',
)


def digest(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def wanted(member_name):
    path = Path(member_name)
    leaf = path.name
    if path.parent.name == 'bin' and (leaf in ('sherpa-onnx-offline.exe', 'sherpa-onnx-offline') or leaf.lower().endswith('.dll')):
        return leaf
    if leaf in ('model.int8.onnx', 'tokens.txt', 'ffmpeg.exe'):
        return leaf
    return None


def extract(path, target):
    if path.suffix == '.zip':
        with ZipFile(path) as archive:
            for entry in archive.infolist():
                dest = wanted(entry.filename)
                if dest:
                    with archive.open(entry) as src, (target / dest).open('wb') as out:
                        shutil.copyfileobj(src, out)
            license_name = 'ffmpeg-7.1.1-essentials_build/LICENSE'
            if license_name in archive.namelist():
                with archive.open(license_name) as src, (target / 'ffmpeg-LICENSE.txt').open('wb') as out:
                    shutil.copyfileobj(src, out)
        return
    with tarfile.open(path, 'r|bz2') as archive:
        for member in archive:
            if not member.isfile():
                continue
            dest = wanted(member.name)
            if not dest:
                continue
            source = archive.extractfile(member)
            with source, (target / dest).open('wb') as out:
                shutil.copyfileobj(source, out)
            if dest == 'sherpa-onnx-offline':
                (target / dest).chmod(0o755)
                break


def download(name, url, expected):
    dest = CACHE / name
    if dest.is_file() and digest(dest) == expected:
        return dest
    print('Downloading', name, flush=True)
    with tempfile.NamedTemporaryFile(dir=CACHE, suffix='.part', delete=False) as out:
        part = Path(out.name)
    try:
        with urlopen(Request(url, headers={'User-Agent': 'Keji-speech-setup'}), timeout=180) as stream, part.open('wb') as out:
            shutil.copyfileobj(stream, out)
        if digest(part) != expected:
            raise ValueError(f'Checksum mismatch for {name}')
        part.replace(dest)
    finally:
        part.unlink(missing_ok=True)
    return dest


def prepare(system=None, machine=None):
    system = system or platform.system()
    machine = machine or platform.machine()
    files = artifacts(system, machine)
    mac = system == 'Darwin'
    if mac and not (shutil.which('ffmpeg') or Path(os.environ.get('KEJI_FFMPEG', '')).is_file()
                    or any((d / 'ffmpeg').is_file() for d in (ROOT/'speech', TARGET))):
        raise SystemExit('macOS requires ffmpeg. Install it with brew install ffmpeg or set KEJI_FFMPEG.')
    CACHE.mkdir(parents=True, exist_ok=True)
    TARGET.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=TARGET.parent) as work:
        stage = Path(work)
        for name, url, expected in files:
            dest = download(name, url, expected)
            if name.endswith(('.zip', '.bz2')):
                extract(dest, stage)
            else:
                shutil.copyfile(dest, stage / name)
        required = ['model.int8.onnx', 'tokens.txt']
        required.extend(['sherpa-onnx-offline'] if mac else ['sherpa-onnx-offline.exe', 'ffmpeg.exe'])
        for name in required:
            if not (stage / name).is_file() or not (stage / name).stat().st_size:
                raise ValueError(f'Missing speech file: {name}')
        for entry in stage.iterdir():
            entry.replace(TARGET / entry.name)
    if not mac:
        for name in OBSOLETE:
            (TARGET / name).unlink(missing_ok=True)
        for leftover in TARGET.glob('ggml*.dll'):
            leftover.unlink()
    print(f'{system} {machine} SenseVoice transcription files verified.')


if __name__ == '__main__':
    prepare()
