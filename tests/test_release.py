import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from tools import receive_release as release
from tools.package_linux import package


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def test_approved_source_only(self):
        sha = 'a' * 40
        artifact = dict(expired=False, workflow_run=dict(id=1),
                        name='keji-' + hashlib.sha256(b'site').hexdigest())
        run = dict(event='push', head_branch='main', head_sha=sha, path='.github/workflows/ci.yml')
        cmd = 'publish ' + sha + ' 123'
        with patch.object(release, 'github', side_effect=[artifact, run, dict(sha=sha)]):
            self.assertEqual(release.authorize(cmd, b'site'), sha)
        for event, head, payload in [('push', 'b' * 40, b'site'), ('pull_request', sha, b'site'),
                                     ('push', sha, b'changed')]:
            with patch.object(release, 'github', side_effect=[artifact, dict(run, event=event), dict(sha=head)]):
                with self.assertRaises(ValueError):
                    release.authorize(cmd, payload)
        with self.assertRaises(ValueError):
            release.authorize(cmd + ' extra', b'site')

    def test_pack_and_unpack(self):
        files = ['server/app.py', 'tools/deploy.py', 'tools/snapshot.py', 'tools/backup.py', 'tools/keji_agent.py',
                 'dist/index.html', 'server/agent_skills/demo/SKILL.md']
        for name in files + ['.env', '.local-data/courses.sqlite3', 'tools/secret.py']:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('example')
        archive = self.root / 'site.zip'
        package(self.root, archive)
        release.unpack(archive, self.root / 'stage')
        with ZipFile(archive) as bundle:
            self.assertEqual(sorted(files), sorted(bundle.namelist()))

    def test_bad_archive(self):
        for name in ['server/../../other', 'tools/.env', 'dist/index.html']:
            archive = self.root / 'bad.zip'
            with ZipFile(archive, 'w') as bundle:
                bundle.writestr(name, 'x')
            with self.assertRaises(ValueError):
                release.unpack(archive, self.root / 'stage')

    def test_switch_and_rollback(self):
        old, new = self.root / 'release-old', self.root / 'release-new'
        old.mkdir()
        new.mkdir()
        link = self.root / 'current'
        if os.name == 'nt':
            # Windows cannot atomically replace a directory symlink. Model the
            # pointer as a file, keeping real replace operations and failures.
            def write_pointer(path, target, target_is_directory=False):
                self.assertTrue(target_is_directory)
                path.write_text(str(target), encoding='utf8')

            def read_pointer(path, strict=False):
                self.assertEqual(path, link)
                return Path(path.read_text(encoding='utf8'))

            for method, implementation in [('symlink_to', write_pointer), ('resolve', read_pointer)]:
                pointer = patch.object(type(link), method, implementation)
                pointer.start()
                self.addCleanup(pointer.stop)
        link.symlink_to(old, target_is_directory=True)
        for failure in ('backup', 'start', 'status', None):
            actions = []

            def service(action):
                actions.append(action)
                if action == failure and (action == 'backup' or link.resolve() == new):
                    raise RuntimeError(action)

            if failure:
                with self.assertRaises(RuntimeError):
                    release.switch(self.root, new, service)
                self.assertEqual(link.resolve(), old)
            else:
                release.switch(self.root, new, service)
                self.assertEqual(link.resolve(), new)
            self.assertEqual(actions[:3], ['status', 'stop', 'backup'])
            self.assertEqual(actions[-2:], ['start', 'status'])
