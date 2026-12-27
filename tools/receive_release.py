"""Forced SSH command for the fourth group's public repository. Keep outside releases."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.request import urlopen
import zipfile

API = 'https://api.github.com/repos/chaomianpkp/ai-course-assistant'
LIMIT = 64 * 1024 * 1024


def github(path):
    with urlopen(API + path, timeout=15) as response:
        return json.load(response)


def authorize(command, payload):
    match = re.fullmatch(r'publish ([0-9a-f]{40}) ([1-9][0-9]{0,19})', command)
    if not match or len(payload) > LIMIT:
        raise ValueError('Invalid release request')
    sha, artifact_id = match.groups()
    artifact = github('/actions/artifacts/' + artifact_id)
    run = github('/actions/runs/' + str(artifact['workflow_run']['id']))
    if (artifact['expired'] or artifact['name'] != 'keji-' + hashlib.sha256(payload).hexdigest()
            or run['event'] != 'push' or run['head_branch'] != 'main'
            or run['path'] != '.github/workflows/ci.yml' or run['head_sha'] != sha
            or github('/commits/main')['sha'] != sha):
        raise ValueError('Unverified or outdated release')
    return sha


def unpack(archive, folder):
    with zipfile.ZipFile(archive) as bundle:
        if sum(item.file_size for item in bundle.infolist()) > LIMIT * 2:
            raise ValueError('Oversized release')
        for item in bundle.infolist():
            path = item.filename.split('/')
            if (path[0] not in ('server', 'tools', 'dist') or '\\' in item.filename
                    or any(not part or part.startswith('.') or ':' in part for part in path)):
                raise ValueError('Unexpected archive path')
            dest = folder.joinpath(*path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open('xb') as stream:
                stream.write(bundle.read(item))
    for name in ('server/app.py', 'tools/deploy.py', 'tools/snapshot.py', 'tools/backup.py', 'tools/keji_agent.py', 'dist/index.html'):
        if not (folder / name).is_file():
            raise ValueError('Incomplete release')


def switch(base, target, call):
    current = base / 'current'
    previous = current.resolve(strict=True)
    if previous.parent != base or not previous.name.startswith('release-'):
        raise ValueError('Invalid active release')

    def point(path):
        link = base / '.next'
        link.unlink(missing_ok=True)
        link.symlink_to(path, target_is_directory=True)
        link.replace(current)

    call('status')
    call('stop')
    try:
        call('backup')
        point(target)
        call('start')
        call('status')
    except BaseException:
        if current.resolve() == target:
            call('stop')
            point(previous)
        call('start')
        call('status')
        raise


def main():
    import fcntl
    os.umask(0o077)
    base = (Path.home() / 'keji-22').resolve()
    with (base / 'publish.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        data = sys.stdin.buffer.read(LIMIT + 1)
        sha = authorize(os.environ.get('SSH_ORIGINAL_COMMAND', ''), data)
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            archive = Path(tmp) / 'site.zip'
            archive.write_bytes(data)
            stage = Path(tmp) / 'site'
            unpack(archive, stage)
            target = base / ('release-' + sha + '-' + Path(tmp).name)
            stage.rename(target)

        def service(action):
            subprocess.run([base / 'service.sh', action], check=True, stdin=subprocess.DEVNULL)

        switch(base, target, service)
        print('Deployed', sha)


if __name__ == '__main__':
    main()
