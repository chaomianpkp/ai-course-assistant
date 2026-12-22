"""Course files live in a local directory. This server never fetches the teaching site and never accepts cookies."""
import base64
import hashlib
import io
import json
import re
import sqlite3
import threading
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree

from server.domain import ValidationError, source_of

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_COURSE_BYTES = 256 * 1024 * 1024
MODEL_FILE_BYTES = 32 * 1024 * 1024
SUFFIXES = {'.pdf', '.ppt', '.pptx', '.doc', '.docx', '.txt', '.md', '.png', '.jpg', '.jpeg', '.zip'}
MEDIA_TYPES = {
    '.pdf': 'application/pdf', '.ppt': 'application/vnd.ms-powerpoint',
    '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    '.doc': 'application/msword',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.txt': 'text/plain; charset=utf-8', '.md': 'text/markdown; charset=utf-8',
    '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.zip': 'application/zip',
}


class MaterialStore:
    """Course files of every account in one table; each account's rows and directory are its own."""

    def __init__(self, db_path, project_root):
        self.db_path = Path(db_path)
        self.project_root = Path(project_root).resolve()
        self.config_path = self.db_path.with_name('materials-dir.json')
        self.config_lock = threading.Lock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.execute('''
                CREATE TABLE IF NOT EXISTS material_files (
                    user_id TEXT NOT NULL, id TEXT NOT NULL, record_id TEXT NOT NULL, filename TEXT NOT NULL,
                    relative_path TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
                    media_type TEXT NOT NULL, source_url TEXT NOT NULL, page_count INTEGER,
                    pages TEXT NOT NULL, saved_at TEXT NOT NULL, root TEXT,
                    PRIMARY KEY(user_id, id), UNIQUE(user_id, record_id, sha256))
            ''')
            if 'root' not in {row['name'] for row in db.execute('PRAGMA table_info(material_files)')}:
                # Tables made before roots were recorded: those rows resolve under the account's directory at deletion time.
                db.execute('ALTER TABLE material_files ADD COLUMN root TEXT')

    def connect(self):
        db = sqlite3.connect(self.db_path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def default_directory(self):
        return (self.db_path.parent / 'materials').resolve()

    def _configured(self):
        """Directories chosen per account; an unreadable or malformed file falls back to the default."""
        if self.config_path.is_file():
            try:
                directories = json.loads(self.config_path.read_text(encoding='utf-8')).get('directories')
                return directories if isinstance(directories, dict) else {}
            except (OSError, ValueError):
                pass
        return {}

    def directory(self, user_id):
        raw = self._configured().get(user_id)
        if isinstance(raw, str) and raw.strip():
            try:
                return self._validate_directory(raw)
            except ValidationError:
                pass
        return self.default_directory()

    def status(self, user_id):
        path = self.directory(user_id)
        path.mkdir(parents=True, exist_ok=True)
        default = self.default_directory()
        return {'directory': str(path), 'defaultDirectory': str(default), 'custom': path != default}

    def set_directory(self, user_id, body):
        if not isinstance(body, dict) or not isinstance(body.get('directory', ''), str):
            raise ValidationError('请提供资料目录')
        raw = body['directory'].strip()
        if not raw:
            return self._save_directory(user_id, None)
        path = self._validate_directory(raw)
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise ValidationError('无法创建该资料目录，请确认这是本机文件夹且服务可以写入') from None
        return self._save_directory(user_id, None if path == self.default_directory() else str(path))

    def _save_directory(self, user_id, value):
        with self.config_lock:
            directories = self._configured()
            if value is None:
                directories.pop(user_id, None)
            else:
                directories[user_id] = value
            self._write(directories)
        return self.status(user_id)

    def forget_directory(self, user_id):
        """Drop one account's directory choice once its files are gone."""
        with self.config_lock:
            directories = self._configured()
            if directories.pop(user_id, None) is not None:
                self._write(directories)

    def _write(self, directories):
        if directories:
            temporary = self.config_path.with_suffix('.json.tmp')
            temporary.write_text(json.dumps({'directories': directories}, ensure_ascii=False), encoding='utf-8')
            temporary.replace(self.config_path)
        else:
            self.config_path.unlink(missing_ok=True)

    def save(self, user_id, record_id, body):
        if not isinstance(body, dict):
            raise ValidationError('文件请求必须是 JSON 对象')
        filename = self._filename(body.get('filename'))
        data = self._bytes(body.get('contentBase64'))
        source_url = body.get('sourceUrl', '')
        if source_url:
            if not isinstance(source_url, str):
                raise ValidationError('附件来源链接无效')
            source_url = source_of({'source': {'url': source_url, 'title': filename, 'locator': ''}})['url']
        elif 'sourceUrl' in body and source_url != '':
            raise ValidationError('附件来源链接无效')
        return self._store(user_id, record_id, filename, data, source_url)

    def save_bytes(self, user_id, record_id, filename, data, source_url='', content_type=''):
        if not isinstance(data, (bytes, bytearray)) or not data or len(data) > MAX_COURSE_BYTES:
            raise ValidationError('文件不能为空，且不能超过256 MiB')
        filename = course_filename(filename, data, content_type)
        if source_url:
            try:
                source_url = source_of({'source': {'url': source_url, 'title': filename, 'locator': ''}})['url']
            except ValidationError:
                source_url = ''
        return self._store(user_id, record_id, filename, bytes(data), source_url)

    def _store(self, user_id, record_id, filename, data, source_url):
        record = self._material(user_id, record_id)
        digest = hashlib.sha256(data).hexdigest()
        file_id = hashlib.sha256(f'{record_id}:{digest}'.encode()).hexdigest()[:24]
        # The account id comes first so two accounts holding the same record never share a path.
        relative = Path(user_id) / record['courseId'] / record_id / f'{file_id}{Path(filename).suffix.lower()}'
        root = self._resolve(user_id)
        target = self._under(root, relative)
        pages = extract_pages(filename, data)
        now = datetime.now(timezone.utc).isoformat()
        page_count = len(pages) or None
        with closing(self.connect()) as db, db:
            existing = db.execute('SELECT * FROM material_files WHERE user_id=? AND record_id=? AND sha256=?',
                                  (user_id, record_id, digest)).fetchone()
            if existing:
                return dict(self._public(existing), duplicate=True)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            db.execute(
                'INSERT INTO material_files (user_id,id,record_id,filename,relative_path,size,sha256,media_type,source_url,page_count,pages,saved_at,root)'
                ' VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (user_id, file_id, record_id, filename, relative.as_posix(), len(data), digest,
                 MEDIA_TYPES[Path(filename).suffix.lower()], source_url, page_count,
                 json.dumps(pages, ensure_ascii=False), now, str(root)))
        return {'id': file_id, 'filename': filename, 'size': len(data), 'pageCount': page_count,
                'sourceUrl': source_url, 'savedAt': now, 'duplicate': False}

    def attach(self, user_id, materials):
        with closing(self.connect()) as db:
            rows = list(db.execute('SELECT * FROM material_files WHERE user_id=? ORDER BY saved_at, id', (user_id,)))
        grouped = {}
        for row in rows:
            grouped.setdefault(row['record_id'], []).append(self._public(row))
        for item in materials:
            item['files'] = grouped.get(item['id'], [])

    def pages_of(self, user_id, record_id, file_id):
        row = self._file_row(user_id, record_id, file_id)
        return {'id': row['id'], 'filename': row['filename'], 'pageCount': row['page_count'],
                'pages': json.loads(row['pages'])}

    def open_file(self, user_id, record_id, file_id):
        row = self._file_row(user_id, record_id, file_id)
        path = self._place(user_id, Path(row['relative_path']))
        if not path.is_file():
            raise KeyError('该文件不在当前资料目录中，可能仍留在更换前的文件夹')
        return path, row['media_type'], row['filename']

    def read_for_course(self, user_id, record_id, file_id, course_id):
        """Return one saved courseware file of this account for a replay of the same course."""
        row = self._file_row(user_id, record_id, file_id)
        if self._material(user_id, record_id)['courseId'] != course_id:
            raise ValidationError('课件不属于这节回放的课程')
        path, media_type, filename = self.open_file(user_id, record_id, file_id)
        data = path.read_bytes()
        if len(data) > MODEL_FILE_BYTES:
            raise ValidationError('课件超过 32MB，无法整份发给模型。文件仍留在资料目录。')
        return {'recordId': record_id, 'fileId': file_id, 'filename': filename,
                'mediaType': media_type, 'pageCount': row['page_count'], 'data': data}

    def paths_of(self, user_id):
        """Where one account's files are stored: the directory each was saved in and its relative path."""
        with closing(self.connect()) as db:
            rows = db.execute('SELECT root, relative_path FROM material_files WHERE user_id=?', (user_id,)).fetchall()
        current, files = None, []
        for row in rows:
            if not row['root']:
                if current is None:
                    current = self.directory(user_id).resolve()
                files.append((current, row['relative_path']))
            else:
                files.append((Path(row['root']), row['relative_path']))
        return files

    def remove_files(self, user_id, files):
        """Delete stored bytes whose rows are gone, each under the directory it was saved in.

        A relative path another row still references stays, so one account's deletion never removes another's copy.
        """
        with closing(self.connect()) as db:
            kept = {row[0] for row in db.execute('SELECT relative_path FROM material_files')}
        for root, relative in files:
            if relative in kept:
                continue
            try:
                root = root.resolve()
                target = self._under(root, relative)
                if not target.is_file():
                    continue
                target.unlink()
                parent = target.parent
                while parent != root and root in parent.parents and not any(parent.iterdir()):
                    parent.rmdir()
                    parent = parent.parent
            except (OSError, ValidationError):
                pass

    def _material(self, user_id, record_id):
        with closing(self.connect()) as db:
            row = db.execute('SELECT course_id, kind FROM records WHERE user_id=? AND id=?', (user_id, record_id)).fetchone()
        if not row or row['kind'] != 'material':
            raise KeyError('资料不存在')
        return {'courseId': row['course_id']}

    def _file_row(self, user_id, record_id, file_id):
        self._material(user_id, record_id)
        with closing(self.connect()) as db:
            row = db.execute('SELECT * FROM material_files WHERE user_id=? AND id=? AND record_id=?',
                             (user_id, file_id, record_id)).fetchone()
        if not row:
            raise KeyError('资料文件不存在')
        return row

    def _resolve(self, user_id):
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', user_id):
            raise ValidationError('账号标识无效')
        root = self.directory(user_id).resolve()
        root.mkdir(parents=True, exist_ok=True)
        return root

    @staticmethod
    def _under(root, relative):
        target = (root / relative).resolve()
        if root != target and root not in target.parents:
            raise ValidationError('文件路径超出资料目录')
        return target

    def _place(self, user_id, relative):
        return self._under(self._resolve(user_id), relative)

    def _validate_directory(self, raw):
        if len(raw) > 240:
            raise ValidationError('资料目录路径过长')
        path = Path(raw)
        if not path.is_absolute():
            raise ValidationError('资料目录必须是本机绝对路径')
        try:
            resolved = path.resolve()
        except OSError:
            raise ValidationError('资料目录无法识别') from None
        if resolved.exists() and not resolved.is_dir():
            raise ValidationError('资料目录必须是文件夹')
        data_root = (self.project_root / '.local-data').resolve()
        inside_project = resolved == self.project_root or self.project_root in resolved.parents
        inside_data = resolved == data_root or data_root in resolved.parents
        if inside_project and not inside_data:
            raise ValidationError('资料目录不能放在项目源码中，请改到 .local-data 下或其他本机位置')
        return resolved

    @staticmethod
    def _filename(name):
        if not isinstance(name, str):
            raise ValidationError('文件名无效')
        name = name.strip()
        if not name or name != Path(name).name or len(name) > 180 or '..' in name:
            raise ValidationError('文件名不能包含路径')
        if Path(name).suffix.lower() not in SUFFIXES:
            raise ValidationError('只能保存 pdf、ppt、pptx、doc、docx、txt、md、png、jpg、zip')
        return name

    @staticmethod
    def _bytes(encoded):
        if not isinstance(encoded, str) or len(encoded) > (MAX_FILE_BYTES * 4 // 3) + 4:
            raise ValidationError('文件内容无效或超过20MB')
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError):
            raise ValidationError('文件内容不是有效的 Base64') from None
        if not data or len(data) > MAX_FILE_BYTES:
            raise ValidationError('文件不能为空，且不能超过20MB')
        return data

    @staticmethod
    def _public(row):
        return {'id': row['id'], 'filename': row['filename'], 'size': row['size'], 'pageCount': row['page_count'],
                'sourceUrl': row['source_url'], 'savedAt': row['saved_at']}


def course_filename(filename, data, content_type):
    if not isinstance(filename, str):
        raise ValidationError('文件名无效')
    name = filename.strip().replace('\\', '_').replace('/', '_')
    if not name or len(name) > 180 or '..' in name or name != Path(name).name:
        raise ValidationError('文件名不能包含路径')
    if is_mp4(name, data, content_type):
        raise ValidationError('导入时跳过视频文件')
    if Path(name).suffix.lower() in SUFFIXES:
        return name
    suffix = sniff_suffix(data, content_type)
    if not suffix:
        raise ValidationError('无法识别课件类型。需要 pdf、ppt、pptx、doc、docx、zip')
    return name + suffix


def is_mp4(name, data, content_type):
    if Path(name).suffix.lower() == '.mp4':
        return True
    kind = (content_type or '').split(';', 1)[0].strip().lower()
    if kind == 'video/mp4':
        return True
    return len(data) > 11 and data[4:8] == b'ftyp'


def sniff_suffix(data, content_type):
    kind = (content_type or '').split(';', 1)[0].strip().lower()
    by_type = {
        'application/pdf': '.pdf', 'application/zip': '.zip', 'application/x-zip-compressed': '.zip',
        'application/vnd.ms-powerpoint': '.ppt',
        'application/vnd.openxmlformats-officedocument.presentationml.presentation': '.pptx',
        'application/msword': '.doc',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document': '.docx',
        'image/png': '.png', 'image/jpeg': '.jpg', 'text/plain': '.txt',
    }
    if kind in by_type:
        return '.pptx' if kind.endswith('presentationml.presentation') else by_type[kind]
    if data.startswith(b'%PDF'):
        return '.pdf'
    if data.startswith(b'\x89PNG'):
        return '.png'
    if data.startswith(b'\xff\xd8\xff'):
        return '.jpg'
    if data.startswith(bytes.fromhex('d0cf11e0')):
        return '.doc' if 'word' in kind else '.ppt'
    if data.startswith(b'PK\x03\x04'):
        return office_or_zip(data)
    return None


def office_or_zip(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            names = package.namelist()
    except zipfile.BadZipFile:
        return None
    if any(name.startswith('ppt/') for name in names):
        return '.pptx'
    if any(name.startswith('word/') for name in names):
        return '.docx'
    return '.zip'


def extract_pages(filename, data):
    suffix = Path(filename).suffix.lower()
    try:
        if suffix in {'.txt', '.md'}:
            return [{'page': 1, 'text': data.decode('utf-8')[:8000]}]
        if suffix == '.pptx':
            return pptx_pages(data)
        if suffix == '.pdf':
            count = pdf_page_count(data)
            return [{'page': index, 'text': ''} for index in range(1, count + 1)]
    except (OSError, UnicodeError, ValueError, zipfile.BadZipFile, ElementTree.ParseError):
        return []
    return []


def pptx_pages(data):
    pages = []
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        names = [name for name in package.namelist() if re.fullmatch(r'ppt/slides/slide\d+\.xml', name)]
        names.sort(key=lambda name: int(re.search(r'\d+', Path(name).stem).group()))
        for index, name in enumerate(names[:200], 1):
            root = ElementTree.fromstring(package.read(name))
            texts = [node.text.strip() for node in root.iter() if node.tag.endswith('}t') and node.text and node.text.strip()]
            pages.append({'page': index, 'text': '\n'.join(texts)[:8000]})
    return pages


def pdf_page_count(data):
    sample = data.decode('latin1', errors='ignore')
    return min(len(re.findall(r'/Type\s*/Page(?!s)\b', sample)), 500)
