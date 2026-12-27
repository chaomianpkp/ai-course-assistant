"""SQLite and attachment snapshots for the shared deployment. No overwrite on restore."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile

if __package__:
    from .backup import backup_database
else:
    from backup import backup_database


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def attachments(dbfile):
    with closing(sqlite3.connect(dbfile.as_uri() + '?mode=ro', uri=True)) as db:
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)] or db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('数据库完整性检查失败')
        return db.execute('SELECT relative_path, size, sha256, user_id FROM material_files').fetchall()


def copy_files(dbfile, source, target=None):
    rows = attachments(dbfile)
    for name, size, checksum, user in rows:
        rel = Path(name)
        if rel.is_absolute() or '..' in rel.parts or not rel.parts or rel.parts[0] != user:
            raise ValueError('附件路径异常')
        file = source / rel
        if file.resolve() != file or file.stat().st_size != size:
            raise ValueError('附件位置或大小异常')
        if target:
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, dest)
            file = dest
        if digest(file) != checksum:
            raise ValueError('附件校验失败')
    return len(rows)


def verify(folder):
    dbfile = folder / 'courses.sqlite3'
    meta = json.loads((folder / 'manifest.json').read_text(encoding='utf8'))
    if dbfile.is_symlink() or digest(dbfile) != meta['sha256']:
        raise ValueError('数据库校验失败')
    if copy_files(dbfile, folder / 'materials') != meta['files']:
        raise ValueError('附件数量异常')
    return meta


def snapshot(source, destination, restore=False):
    source = Path(source).resolve()
    destination = Path(destination).absolute()
    if destination.exists() or destination.is_symlink():
        raise FileExistsError('请指定新的目录，禁止覆盖现有数据')
    if restore:
        verify(source)
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    work = Path(tempfile.mkdtemp(dir=destination.parent, prefix='.keji-')).resolve()
    try:
        dbfile = backup_database(source / 'courses.sqlite3', work / 'courses.sqlite3')
        count = copy_files(dbfile, source / 'materials', work / 'materials')
        if restore:
            with closing(sqlite3.connect(dbfile)) as db, db:
                db.execute('DELETE FROM sessions')
                db.execute('UPDATE material_files SET root=?', (str(destination.resolve() / 'materials'),))
            attachments(dbfile)
        else:
            meta = dict(created=datetime.now(timezone.utc).isoformat(), files=count, sha256=digest(dbfile))
            (work / 'manifest.json').write_text(json.dumps(meta), encoding='utf8')
            verify(work)
        if destination.exists() or destination.is_symlink():
            raise FileExistsError('目标已存在')
        work.rename(destination)
    finally:
        if work.exists():
            shutil.rmtree(work)
    return count


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['backup', 'verify', 'restore'])
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path, nargs='?')
    args = parser.parse_args()
    if args.action == 'verify':
        print(verify(args.source.resolve()))
    elif not args.destination:
        parser.error('请指定输出目录')
    else:
        print(args.action, 'ok, files:', snapshot(args.source, args.destination, args.action == 'restore'))
