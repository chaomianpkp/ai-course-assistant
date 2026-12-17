"""Prepare the pinned Windows x64 SenseVoice engine for source use or packaging."""
import hashlib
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
    if path.parent.name == 'bin' and (leaf == 'sherpa-onnx-offline.exe' or leaf.lower().endswith('.dll')):
        return leaf
    if leaf in ('model.int8.onnx', 'tokens.txt', 'ffmpeg.exe'):
        return leaf
    return None


def extract(path):
    if path.suffix == '.zip':
        with ZipFile(path) as archive:
            for entry in archive.infolist():
                dest = wanted(entry.filename)
                if dest:
                    with archive.open(entry) as src, (TARGET / dest).open('wb') as out:
                        shutil.copyfileobj(src, out)
            license_name = 'ffmpeg-7.1.1-essentials_build/LICENSE'
            if license_name in archive.namelist():
                with archive.open(license_name) as src, (TARGET / 'ffmpeg-LICENSE.txt').open('wb') as out:
                    shutil.copyfileobj(src, out)
        return
    with tarfile.open(path, 'r:bz2') as archive:
        for member in archive.getmembers():
            if not member.isfile():
                continue
            dest = wanted(member.name)
            if not dest:
                continue
            source = archive.extractfile(member)
            with (TARGET / dest).open('wb') as out:
                shutil.copyfileobj(source, out)


def prepare():
    CACHE.mkdir(parents=True, exist_ok=True)
    TARGET.mkdir(parents=True, exist_ok=True)
    for name in OBSOLETE:
        (TARGET / name).unlink(missing_ok=True)
    for leftover in TARGET.glob('ggml*.dll'):
        leftover.unlink()
    for name, url, expected in FILES:
        dest = CACHE / name
        if not dest.is_file() or digest(dest) != expected:
            part = dest.with_suffix(dest.suffix + '.part')
            with urlopen(Request(url, headers={'User-Agent': 'Keji-speech-setup'}), timeout=180) as stream, part.open('wb') as out:
                shutil.copyfileobj(stream, out)
            if digest(part) != expected:
                raise ValueError(f'Checksum mismatch for {name}')
            part.replace(dest)
        if name.endswith(('.zip', '.bz2')):
            extract(dest)
        else:
            shutil.copyfile(dest, TARGET / name)
    print('Windows SenseVoice transcription files verified.')


if __name__ == '__main__':
    prepare()
