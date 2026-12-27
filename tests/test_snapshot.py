from contextlib import closing
import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest

from server.app import handler_for
from server.repository import CourseRepository
from tools.snapshot import snapshot, verify


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.data = self.root / 'data'
        self.saved = self.root / 'saved'
        self.new = self.root / 'new'
        dbfile = self.data / 'courses.sqlite3'
        handler_for(CourseRepository(dbfile)).replay_service.close()
        self.file = self.data / 'materials' / 'one' / 'test.txt'
        self.file.parent.mkdir(parents=True)
        self.file.write_bytes(b'example')
        with closing(sqlite3.connect(dbfile)) as db, db:
            db.execute("INSERT INTO users VALUES ('one','test@example.org','dummy','now')")
            db.execute("INSERT INTO sessions VALUES ('dummy','one','now',1)")
            db.execute("INSERT INTO courses VALUES ('one','course','demo')")
            db.execute("""INSERT INTO material_files VALUES
                       ('one','file','record','test.txt','one/test.txt',7,?,'text/plain','',NULL,'[]','now',?)""",
                       (hashlib.sha256(b'example').hexdigest(), str(self.data / 'materials')))

    def test_roundtrip_and_no_overwrite(self):
        self.assertEqual(snapshot(self.data, self.saved), 1)
        self.assertEqual(verify(self.saved)['files'], 1)
        self.file.write_bytes(b'changed')
        snapshot(self.saved, self.new, True)
        with closing(sqlite3.connect(self.new / 'courses.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT user_id,name FROM courses').fetchall(), [('one','demo')])
            self.assertEqual(db.execute('SELECT count(*) FROM sessions').fetchone()[0], 0)
            root, rel = db.execute('SELECT root,relative_path FROM material_files').fetchone()
            self.assertEqual((Path(root) / rel).read_bytes(), b'example')
        with self.assertRaises(FileExistsError):
            snapshot(self.saved, self.data, True)
        self.assertEqual(self.file.read_bytes(), b'changed')

    def test_corruption_and_missing_files(self):
        snapshot(self.data, self.saved)
        (self.saved / 'materials/one/test.txt').write_bytes(b'invalid')
        with self.assertRaises(ValueError):
            snapshot(self.saved, self.new, True)
        self.file.unlink()
        with self.assertRaises(FileNotFoundError):
            snapshot(self.data, self.new)
        self.assertFalse(self.new.exists())

    def test_database_changed(self):
        snapshot(self.data, self.saved)
        with (self.saved / 'courses.sqlite3').open('ab') as f:
            f.write(b'changed')
        with self.assertRaises(ValueError):
            snapshot(self.saved, self.new, True)
        self.assertFalse(self.new.exists())
