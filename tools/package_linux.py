"""Build a minimal server archive from a clean checkout after the Vue build."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED


def package(root, output):
    files = list((root / 'server').rglob('*.py'))
    files.extend((root / 'server/agent_skills').glob('*/SKILL.md'))
    files.extend(p for p in (root / 'dist').rglob('*') if p.is_file())
    files.extend(root / 'tools' / name for name in ('deploy.py', 'snapshot.py', 'backup.py', 'keji_agent.py'))
    if not (root / 'dist/index.html').is_file():
        raise ValueError('Run npm run build first')
    with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
        for path in sorted(files):
            name = path.relative_to(root)
            if path.is_symlink() or any(part.startswith('.') for part in name.parts):
                raise ValueError('Unexpected file in build')
            archive.write(path, name.as_posix())


if __name__ == '__main__':
    package(Path(__file__).resolve().parents[1], 'site.zip')
