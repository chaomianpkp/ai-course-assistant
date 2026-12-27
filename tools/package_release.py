"""Package the built local app without databases, credentials or development caches."""
from pathlib import Path
import argparse
import zipfile

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output', type=Path)
parser.add_argument('--with-speech', action='store_true', help='Bundle the verified Windows x64 SenseVoice engine, model and ffmpeg')
args = parser.parse_args()
name = '课迹_语音字幕与多模态整理版.zip' if args.with_speech else '课迹第三阶段可运行版.zip'
output = args.output or ROOT.parent / name
if not (ROOT / 'dist/index.html').is_file():
    raise SystemExit('Run npm run build first')
folders = ['dist', 'server', 'browser-extension', 'examples', 'docs/stage3']
files = ['README.md', 'tools/keji_agent.py', 'tools/deploy.py', 'tools/snapshot.py', 'tools/install_linux_speech.py', '.env.example', 'start-keji.cmd', 'tools/start.ps1', 'tools/seed_demo.py', 'tools/backup.py', 'tools/prepare_speech.py']
if args.with_speech:
    from prepare_speech import prepare, TARGET
    prepare('Windows', 'x64')
with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
    for folder in folders:
        for path in (ROOT / folder).rglob('*'):
            if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc':
                archive.write(path, 'keji-stage3/' + path.relative_to(ROOT).as_posix())
    for name in files:
        archive.write(ROOT / name, 'keji-stage3/' + name)
    if args.with_speech:
        for path in TARGET.iterdir():
            if path.is_file() and (path.name in ('sherpa-onnx-offline.exe', 'model.int8.onnx', 'tokens.txt', 'ffmpeg.exe') or
                                   path.name.endswith('-LICENSE.txt') or path.suffix.lower() == '.dll'):
                archive.write(path, 'keji-stage3/speech/' + path.name)
print(output)
