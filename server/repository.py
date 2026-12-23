"""SQLite transaction boundary; content versions and student state are separate and scoped to one account."""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import secrets
import sqlite3

from server.domain import ConflictError, ValidationError, parse_homework, text

# Single-user tables from before account isolation. Keep their rows under legacy_*.
LEGACY_TABLES = ('courses', 'records', 'history', 'student_state', 'course_sync', 'imports',
                 'replays', 'replay_versions', 'replay_frames', 'replay_jobs', 'learning_tasks', 'material_files')
# All student-owned course data must also be included in account cleanup.
ACCOUNT_TABLES = LEGACY_TABLES + ('study_items', 'study_attempts')


def _table_exists(db, table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def delete_account_data(db, user_id):
    """Delete every row owned by one account inside the caller's transaction; returns the deleted row counts."""
    return {table: db.execute(f'DELETE FROM {table} WHERE user_id=?', (user_id,)).rowcount
            for table in ACCOUNT_TABLES if _table_exists(db, table)}


def account_data_summary(db, user_id):
    """How much one account owns: courses, records, replays, learning tasks, course files and stored bytes."""
    counts = {table: db.execute(f'SELECT COUNT(*) FROM {table} WHERE user_id=?', (user_id,)).fetchone()[0]
              for table in ACCOUNT_TABLES if _table_exists(db, table)}
    size = db.execute('SELECT COALESCE(SUM(size),0) FROM material_files WHERE user_id=?', (user_id,)).fetchone()[0] \
        if _table_exists(db, 'material_files') else 0
    return {'courses': counts.get('courses', 0), 'records': counts.get('records', 0),
            'replays': counts.get('replays', 0), 'tasks': counts.get('learning_tasks', 0),
            'files': counts.get('material_files', 0), 'bytes': size}


class CourseRepository:
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            legacy = self._legacy_tables(db)
            if legacy:
                clash = [name for name in legacy if _table_exists(db, f'legacy_{name}')]
                if clash:
                    raise RuntimeError('数据库升级失败：' + '、'.join(f'{name} 和 legacy_{name}' for name in clash)
                                       + ' 同时存在。请先备份数据库，确认两张表的内容后手动删除或改名其中一张。')
                db.execute('DROP INDEX IF EXISTS one_active_replay_job')
                for name in legacy:
                    db.execute(f'ALTER TABLE {name} RENAME TO legacy_{name}')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS courses (user_id TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL, PRIMARY KEY(user_id, id));
                CREATE TABLE IF NOT EXISTS records (
                    user_id TEXT NOT NULL, id TEXT NOT NULL, course_id TEXT NOT NULL, kind TEXT NOT NULL,
                    data TEXT NOT NULL, version INTEGER NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(user_id, id));
                CREATE TABLE IF NOT EXISTS history (
                    user_id TEXT NOT NULL, record_id TEXT NOT NULL, version INTEGER NOT NULL, data TEXT NOT NULL,
                    recorded_at TEXT NOT NULL, PRIMARY KEY(user_id, record_id, version));
                CREATE TABLE IF NOT EXISTS student_state (
                    user_id TEXT NOT NULL, record_id TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(user_id, record_id));
                CREATE TABLE IF NOT EXISTS course_sync (
                    user_id TEXT NOT NULL, course_id TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(user_id, course_id));
                CREATE TABLE IF NOT EXISTS imports (
                    id INTEGER PRIMARY KEY, user_id TEXT NOT NULL, created_at TEXT NOT NULL, summary TEXT NOT NULL);
            ''')

    @staticmethod
    def _legacy_tables(db):
        """Business tables that exist without user_id, written before accounts."""
        found = []
        for name in LEGACY_TABLES:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() and \
                    'user_id' not in {row['name'] for row in db.execute(f'PRAGMA table_info({name})')}:
                found.append(name)
        return found

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def create_course(self, user_id, body):
        import re
        if not isinstance(body, dict):
            raise ValidationError('课程必须为 JSON 对象')
        course = {'id': text(body, 'id', 80), 'name': text(body, 'name', 200)}
        if not re.fullmatch(r'[A-Za-z0-9_-]+', course['id']):
            raise ValidationError('课程编号只能包含字母、数字、下划线或横线')
        with closing(self.connect()) as db, db:
            existing = db.execute('SELECT * FROM courses WHERE user_id=? AND id=?', (user_id, course['id'])).fetchone()
            if existing and existing['name'] != course['name']:
                raise ValidationError('课程编号已存在，请使用原课程或换一个编号')
            db.execute('INSERT OR IGNORE INTO courses VALUES (?,?,?)', (user_id, course['id'], course['name']))
        return course

    @staticmethod
    def _save_record(db, user_id, record, old, now):
        """Write the current record and its snapshot in the caller's transaction."""
        encoded = json.dumps(record, ensure_ascii=False, sort_keys=True)
        if old and old['data'] == encoded:
            return 'unchanged', old['version']
        version = old['version'] + 1 if old else 1
        if old:
            db.execute('UPDATE records SET data=?, version=?, updated_at=? WHERE user_id=? AND id=?',
                       (encoded, version, now, user_id, record['id']))
        else:
            db.execute('INSERT INTO records VALUES (?,?,?,?,?,?,?)',
                       (user_id, record['id'], record['courseId'], record['kind'], encoded, version, now))
        db.execute('INSERT INTO history VALUES (?,?,?,?,?)', (user_id, record['id'], version, encoded, now))
        return ('updated' if old else 'inserted'), version

    def save_homework(self, user_id, body, record_id=None):
        record = parse_homework(body)
        course_id = record['courseId']
        due = datetime.fromisoformat(record['due'])
        with closing(self.connect()) as db, db:
            # Serialize the version and duplicate checks with the write, including across tabs.
            db.execute('BEGIN IMMEDIATE')
            old = None
            previous = None
            if record_id is not None:
                base = body.get('baseVersion')
                if type(base) is not int or base < 1:
                    raise ValidationError('编辑需要提供有效的原版本号')
                old = db.execute("SELECT * FROM records WHERE user_id=? AND id=? AND kind='deadline'",
                                 (user_id, record_id)).fetchone()
                previous = json.loads(old['data']) if old else None
                if not previous or not previous.get('manual'):
                    raise KeyError('个人作业不存在')
                if old['course_id'] != course_id:
                    raise ValidationError('不能更改作业所属课程')
                if old['version'] != base:
                    raise ConflictError('作业已有新版本，请刷新后重新核对')
            elif not db.execute('SELECT 1 FROM courses WHERE user_id=? AND id=?', (user_id, course_id)).fetchone():
                raise KeyError('课程不存在，请先创建或导入课程')

            record['id'] = record_id or secrets.token_hex(12)
            # A later import may match this deadline. It must not block edits to personal notes.
            if not previous or previous['title'] != record['title'] or datetime.fromisoformat(previous['due']) != due:
                rows = db.execute("SELECT data FROM records WHERE user_id=? AND course_id=? AND kind='deadline' AND id<>?",
                                  (user_id, course_id, record['id']))
                for row in rows:
                    other = json.loads(row['data'])
                    if other['title'] == record['title'] and datetime.fromisoformat(other['due']) == due:
                        raise ConflictError('本课程已有同名且截止时间相同的作业，请核对截止清单')
            _, version = self._save_record(db, user_id, record, old, datetime.now(timezone.utc).isoformat())
            return {'id': record['id'], 'version': version}

    def save_import(self, user_id, bundle):
        now = datetime.now(timezone.utc).isoformat()
        counts = {'inserted': 0, 'updated': 0, 'unchanged': 0}
        with closing(self.connect()) as db, db:
            db.execute('INSERT INTO courses VALUES (?,?,?) ON CONFLICT(user_id, id) DO UPDATE SET name=excluded.name',
                       (user_id, bundle.course['id'], bundle.course['name']))
            for record in bundle.records:
                old = db.execute('SELECT * FROM records WHERE user_id=? AND id=?', (user_id, record['id'])).fetchone()
                if old and record.get('submissionStatus', 'unknown') == 'unknown':
                    previous = json.loads(old['data']).get('submissionStatus')
                    if previous in ('submitted', 'graded'):
                        record = dict(record, submissionStatus=previous)
                change, _ = self._save_record(db, user_id, record, old, now)
                counts[change] += 1
            if bundle.collection is not None:
                snapshot = dict(bundle.collection)
                # A legacy extension or a failed optional scan must not erase a complete catalog.
                if 'recordings' in snapshot:
                    # A late upload after an account switch must not bind to another student's lesson.
                    def identify(lesson):
                        identity = [user_id, bundle.course['id'], lesson['time'], lesson['title']]
                        return hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]

                    snapshot['recordings'] = [dict(r, id=identify(r)) for r in snapshot['recordings']]
                else:
                    old = db.execute('SELECT data FROM course_sync WHERE user_id=? AND course_id=?',
                                     (user_id, bundle.course['id'])).fetchone()
                    previous = json.loads(old['data']) if old else {}
                    if 'recordings' in previous:
                        snapshot.update(recordings=previous['recordings'],
                                        recordingsCheckedAt=previous['recordingsCheckedAt'], recordingsStale=True)
                db.execute('INSERT OR REPLACE INTO course_sync VALUES (?,?,?)',
                           (user_id, bundle.course['id'], json.dumps(snapshot, ensure_ascii=False, sort_keys=True)))
            db.execute('INSERT INTO imports(user_id, created_at, summary) VALUES (?,?,?)', (user_id, now, json.dumps(counts)))
            # A per-account ordinal: the global row id would tell one student how many imports others made in between.
            import_id = db.execute('SELECT COUNT(*) FROM imports WHERE user_id=?', (user_id,)).fetchone()[0]
            materials = [{'id': record['id'], 'source': record['source']}
                         for record in bundle.records if record['kind'] == 'material']
            return dict(counts, importId=import_id, materials=materials)

    def revision(self, user_id):
        """Account-local changes, including files arriving after the directory import."""
        with closing(self.connect()) as db:
            imports = db.execute("SELECT count(*) FROM imports WHERE user_id=?", (user_id,)).fetchone()[0]
            files = db.execute("SELECT count(*) FROM material_files WHERE user_id=?", (user_id,)).fetchone()[0]
            # Personal edits create versions without adding teaching-site imports.
            versions = db.execute("SELECT coalesce(sum(version),0) FROM records WHERE user_id=? AND kind='deadline'",
                                  (user_id,)).fetchone()[0]
            return f'{imports}:{files}:{versions}'

    def catalog(self, user_id):
        with closing(self.connect()) as db:
            records = []
            for row in db.execute('SELECT r.*, COALESCE(s.done,0) AS done FROM records r LEFT JOIN student_state s ON s.user_id=r.user_id AND s.record_id=r.id WHERE r.user_id=? ORDER BY r.updated_at DESC,r.id', (user_id,)):
                records.append(dict(json.loads(row['data']), version=row['version'], updatedAt=row['updated_at'], done=bool(row['done'])))
            return {'courses': [dict(r) for r in db.execute('SELECT id, name FROM courses WHERE user_id=? ORDER BY name', (user_id,))],
                    'collections': [dict(json.loads(r['data']), courseId=r['course_id']) for r in db.execute('SELECT * FROM course_sync WHERE user_id=?', (user_id,))],
                    'materials': [r for r in records if r['kind'] == 'material'],
                    'deadlines': [r for r in records if r['kind'] == 'deadline'],
                    'schedules': [r for r in records if r['kind'] == 'schedule']}

    def set_done(self, user_id, record_id, done):
        with closing(self.connect()) as db, db:
            row = db.execute("SELECT id FROM records WHERE user_id=? AND id=? AND kind='deadline'", (user_id, record_id)).fetchone()
            if not row:
                raise KeyError('截止项不存在')
            db.execute('INSERT INTO student_state VALUES (?,?,?) ON CONFLICT(user_id, record_id) DO UPDATE SET done=excluded.done', (user_id, record_id, int(done)))
        return {'id': record_id, 'done': done}

    def history(self, user_id, record_id):
        with closing(self.connect()) as db:
            return [dict(version=r['version'], recordedAt=r['recorded_at'], record=json.loads(r['data']))
                    for r in db.execute('SELECT * FROM history WHERE user_id=? AND record_id=? ORDER BY version DESC', (user_id, record_id))]
