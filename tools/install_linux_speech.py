"""Install pinned x86-64 Linux speech tools from a private cache, without sudo."""
import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tarfile
import tempfile
from urllib.request import urlopen

FILES = [
    [
        "engine.tar.bz2",
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/v2.0.3/sherpa-onnx-v2.0.3-linux-x64-shared-no-tts.tar.bz2",
        "c16987540bc90cd10bab271023b2dcfb0864892b5af74cb1c9a9c7f1c4efe3af"
    ],
    [
        "model.tar.bz2",
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2",
        "7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e"
    ],
    [
        "ffmpeg.tar.xz",
        "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-12-27-12-42/ffmpeg-N-130976-g4bb3912254-linux64-lgpl.tar.xz",
        "48087451eaed19b9ee707fcc373fc556601975cebbd394b7776196e5dd1c3e7f"
    ]
]

def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as src:
        for chunk in iter(lambda: src.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def obtain(cache, name, url, expected):
    path = cache / name
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as stream:
            temp = Path(stream.name)
            try:
                with urlopen(url, timeout=180) as response:
                    shutil.copyfileobj(response, stream)
                stream.flush()
                if digest(temp) != expected:
                    raise ValueError(f'Checksum mismatch: {name}')
                temp.rename(path)
            finally:
                temp.unlink(missing_ok=True)
    if digest(path) != expected:
        raise ValueError(f'Checksum mismatch: {name}')
    return path


def unpack(engine, model, ffmpeg, folder):
    for archive, names in [(engine, {'bin/sherpa-onnx-offline', 'lib/libonnxruntime.so',
                                     'lib/libsherpa-onnx-cxx-api.so', 'lib/libsherpa-onnx-c-api.so'}),
                           (model, {'model.int8.onnx', 'tokens.txt'}),
                           (ffmpeg, {'bin/ffmpeg'})]:
        with tarfile.open(archive, 'r|*') as tar:
            for member in tar:
                relative = member.name.partition('/')[2]
                if member.isfile() and relative in names:
                    target = folder / relative
                    target.parent.mkdir(exist_ok=True)
                    with tar.extractfile(member) as src, target.open('xb') as out:
                        shutil.copyfileobj(src, out)
                    names.remove(relative)
                    if not names:
                        break
        if names:
            raise ValueError(f'Missing files: {names}')
    (folder / 'bin/ffmpeg').rename(folder / 'ffmpeg')
    for exe in ('ffmpeg', 'bin/sherpa-onnx-offline'):
        (folder / exe).chmod(0o700)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', type=Path)
    parser.add_argument('--cache', type=Path, required=True)
    args = parser.parse_args()
    if platform.system() != 'Linux' or platform.machine() != 'x86_64':
        parser.error('Linux x86_64 only')
    os.umask(0o077)
    target = args.target.absolute()
    if target.exists() or target.is_symlink():
        parser.error('Use a new installation directory')
    args.cache.mkdir(parents=True, exist_ok=True)
    archives = [obtain(args.cache, *item) for item in FILES]
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / 'speech'
        stage.mkdir()
        unpack(*archives, stage)
        subprocess.run([stage / 'ffmpeg', '-version'], check=True, stdout=subprocess.DEVNULL)
        stage.rename(target)
    print('Installed', target)


if __name__ == '__main__':
    main()
