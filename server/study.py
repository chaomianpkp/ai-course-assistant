"""Course-bound assistant outputs, immutable homework revisions and graded practice."""
from contextlib import closing
from datetime import datetime, timezone
import json
import re
import secrets

from server.domain import ConflictError, ValidationError, text

INSTRUCTIONS = {
    'draft': (
        '先用 list_assignments 或 read_material 查阅选定作业，再检索本课资料或字幕。只给可修改的分段初稿，每段用空行分隔，'
        '每段都要有本轮来源编号（例如 [S1]），不单列标题和参考文献。'
        '缺少必要条件时只返回以“材料不足”开头的缺口说明，附本轮来源。'),
    'outline': '生成按主题组织的复习大纲，列出关键概念、自测目标和本轮来源编号，例如 [S1]。',
    'quiz': (
        '出单选模拟题。最终 answer 为一个 JSON 字符串，不加代码围栏。结构为 '
        '{"title":"试卷名","questions":[{"prompt":"题干","options":["甲","乙","丙","丁"],'
        '"answer":"A","explanation":"解析及依据 [S1]"}]}。每题四个不同选项，不写字母前缀，'
        '正确选项为大写 A 到 D，每题解析必须引用本轮真实来源。没有依据时只返回以“材料不足”开头的带来源说明。'),
}


def assignment_context(catalog, record):
    """Resolve the deadline and the separately imported requirements to one revision history."""
    if record['kind'] != 'deadline' and record.get('category') != '作业要求':
        raise ValidationError('请选择作业或作业要求')

    def matches(other):
        return (other['courseId'] == record['courseId'] and
                all(other['source'][key] == record['source'][key] for key in ('url', 'locator')))

    deadline = record if record['kind'] == 'deadline' else next(
        (d for d in catalog['deadlines'] if matches(d)), None)
    requirement = record if record['kind'] == 'material' else next(
        (m for m in catalog['materials'] if m['category'] == '作业要求' and matches(m)), None)
    primary = deadline or record
    context = dict(title=primary['title'], kind=primary['kind'], recordId=primary['id'],
                   recordVersion=primary['version'])
    if deadline and requirement:
        context.update(requirementId=requirement['id'], requirementVersion=requirement['version'])
    return context


def now():
    return datetime.now(timezone.utc).isoformat()


def references(value):
    return set(re.findall(r'\[(S[0-9]+)\]', value))


def parse_quiz(answer):
    try:
        raw = json.loads(answer.strip().removeprefix('```json').removesuffix('```'))
    except (ValueError, RecursionError):
        raise ValidationError('模拟卷格式错误，请按题目格式重新生成') from None
    if not isinstance(raw, dict) or set(raw) != {'title', 'questions'}:
        raise ValidationError('模拟卷需要标题和题目')
    questions = raw['questions']
    if not isinstance(questions, list) or not 1 <= len(questions) <= 20:
        raise ValidationError('每份试卷限 1 到 20 道题')
    result = []
    for index, item in enumerate(questions, 1):
        if not isinstance(item, dict) or set(item) != {'prompt', 'options', 'answer', 'explanation'}:
            raise ValidationError(f'第 {index} 题结构无效')
        options = item['options']
        if (not isinstance(options, list) or len(options) != 4 or
                any(not isinstance(s, str) or not s.strip() or len(s) > 500 for s in options) or
                len({s.strip() for s in options}) != 4 or item['answer'] not in ('A', 'B', 'C', 'D')):
            raise ValidationError(f'第 {index} 题需要四个不同选项和一个正确答案')
        explanation = text(item, 'explanation', 2000)
        if not references(explanation):
            raise ValidationError(f'第 {index} 题缺少解析依据')
        result.append(dict(prompt=text(item, 'prompt', 1000), options=options,
                           answer=item['answer'], explanation=explanation))
    return text(raw, 'title', 120), result


def validate_draft(content, sources):
    for paragraph in re.split(r'\n\s*\n', content.strip()):
        refs = references(paragraph)
        if not refs or not refs.issubset(sources):
            raise ValidationError('每段草稿都要标注这份作业已有的来源编号，例如 [S1]。')


class StudyStore:
    def __init__(self, repo):
        self.repo = repo
        with closing(repo.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS study_items (
                    user_id TEXT NOT NULL, id TEXT NOT NULL, course_id TEXT NOT NULL,
                    kind TEXT NOT NULL, record_id TEXT NOT NULL, title TEXT NOT NULL,
                    version INTEGER NOT NULL, created_at TEXT NOT NULL, confirmed_at TEXT,
                    payload TEXT NOT NULL, PRIMARY KEY(user_id,id));
                CREATE UNIQUE INDEX IF NOT EXISTS draft_revision ON study_items(user_id,record_id,version)
                    WHERE kind='draft';
                CREATE TABLE IF NOT EXISTS study_attempts (
                    user_id TEXT NOT NULL, item_id TEXT NOT NULL, id TEXT NOT NULL, submitted_at TEXT NOT NULL,
                    answers TEXT NOT NULL, correct INTEGER NOT NULL, PRIMARY KEY(user_id,item_id,id));
            """)

    @staticmethod
    def _latest(db, uid, record_id):
        return db.execute("""SELECT coalesce(max(version),0) FROM study_items
                          WHERE user_id=? AND record_id=? AND kind='draft'""", (uid, record_id)).fetchone()[0]

    @staticmethod
    def _current(db, uid, course, record, payload):
        # A newly synced counterpart can change the assignment without
        # bumping either recorded version. Resolve it in this transaction.
        rows = db.execute("""SELECT data, version FROM records
                           WHERE user_id=? AND course_id=? AND kind IN ('deadline','material')
                           ORDER BY updated_at DESC, id""", (uid, course))
        catalog = {'deadlines': [], 'materials': []}
        selected = None
        for row in rows:
            entry = dict(json.loads(row['data']), version=row['version'])
            if entry['kind'] == 'material' and entry.get('category') != '作业要求':
                continue
            catalog[entry['kind'] + 's'].append(entry)
            if entry['id'] == record:
                selected = entry
        if not selected:
            return False
        current = assignment_context(catalog, selected)
        return (current['recordId'] == record and
                all(current.get(k) == payload.get(k)
                    for k in ('recordVersion', 'requirementId', 'requirementVersion')))

    @staticmethod
    def _insert(db, uid, course, kind, record, title, version, payload):
        item_id = secrets.token_hex(12)
        db.execute("""INSERT INTO study_items
                   (user_id,id,course_id,kind,record_id,title,version,created_at,payload)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                   (uid, item_id, course, kind, record, title, version, now(), json.dumps(payload, ensure_ascii=False)))
        return item_id

    def publish(self, uid, course, turn, answer, sources):
        """Only an explicitly requested product from a validated assistant turn may be stored."""
        kind = turn['product']
        context = turn['context']
        record = context.get('recordId', '')
        title = context.get('title') or turn['question'][:70]
        payload = dict(sources=sources, content=answer, author='ai')
        if answer.startswith('材料不足') or answer.startswith('缺少材料'):
            if kind != 'draft':
                return None
            kind = 'gap'
        elif kind == 'draft':
            assignment_ids = {context['recordId'], context.get('requirementId', '')}
            if not any(s.get('recordId') in assignment_ids for s in turn['sources'].values()):
                raise ValidationError('请先查阅所选作业要求，再给出草稿。')
            validate_draft(answer, sources)
        elif kind == 'quiz':
            title, questions = parse_quiz(answer)
            for question in questions:
                if not references(question['explanation']).issubset(sources):
                    raise ValidationError('试题引用了本轮之外的资料')
            payload.update(content='', questions=questions)
        elif kind != 'outline':
            raise ValidationError('未知学习内容')
        if kind != 'gap' and not any(s.get('recordId') or s.get('replayId') for s in sources.values()):
            raise ValidationError('请先查阅当前课程的实际资料、作业或字幕并引用，资料不全时只说明缺口。')
        with closing(self.repo.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM courses WHERE user_id=? AND id=?', (uid, course)).fetchone():
                raise ValidationError('课程不存在')
            if kind in ('draft', 'gap'):
                if not self._current(db, uid, course, record, context):
                    raise ValidationError('作业要求已更新，请重新生成。')
                payload.update({key: context[key] for key in ('recordVersion', 'requirementId', 'requirementVersion')
                                if key in context})
            version = self._latest(db, uid, record) + 1 if kind == 'draft' else 1
            return self._insert(db, uid, course, kind, record, title, version, payload)

    def list(self, uid):
        with closing(self.repo.connect()) as db:
            return [dict(row) for row in db.execute("""
                SELECT s.id, s.course_id AS courseId, s.kind, s.record_id AS recordId, s.title,
                       s.version, s.created_at AS createdAt, s.confirmed_at AS confirmedAt,
                       (SELECT count(*) FROM study_attempts a WHERE a.user_id=s.user_id AND a.item_id=s.id) AS attempts
                FROM study_items s WHERE s.user_id=? ORDER BY s.created_at DESC, s.id""", (uid,))]

    @staticmethod
    def _read(db, uid, item_id):
        row = db.execute('SELECT * FROM study_items WHERE user_id=? AND id=?', (uid, item_id)).fetchone()
        if not row:
            raise KeyError('学习记录不存在')
        return row, json.loads(row['payload'])

    def detail(self, uid, item_id):
        with closing(self.repo.connect()) as db:
            db.execute('BEGIN')
            row, payload = self._read(db, uid, item_id)
            if row['kind'] == 'draft':
                payload['current'] = self._current(db, uid, row['course_id'], row['record_id'], payload)
            if row['kind'] == 'quiz':
                attempts = [dict(id=a['id'], submittedAt=a['submitted_at'], answers=json.loads(a['answers']),
                                 correct=a['correct']) for a in db.execute("""
                    SELECT * FROM study_attempts WHERE user_id=? AND item_id=? ORDER BY submitted_at DESC""",
                    (uid, item_id))]
                payload['attempts'] = attempts
                if not attempts:
                    payload['questions'] = [dict(prompt=q['prompt'], options=q['options']) for q in payload['questions']]
                    payload['sources'] = {}
            return dict(payload, id=item_id, courseId=row['course_id'], kind=row['kind'], title=row['title'],
                        recordId=row['record_id'], version=row['version'], confirmedAt=row['confirmed_at'])

    def update(self, uid, item_id, body):
        if not isinstance(body, dict):
            raise ValidationError('请提供有效操作')
        action = body.get('action')
        with closing(self.repo.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row, payload = self._read(db, uid, item_id)
            if row['kind'] == 'quiz' and action == 'submit':
                return self._submit(db, uid, item_id, payload['questions'], body)
            if row['kind'] != 'draft' or action not in ('edit', 'confirm'):
                raise ValidationError('此记录不支持该操作')
            record = row['record_id']
            if not self._current(db, uid, row['course_id'], record, payload):
                raise ConflictError('作业要求已更新，请根据最新要求重新生成。')
            if row['version'] != self._latest(db, uid, record):
                raise ConflictError('已有更新版本，请核对最新草稿。')
            if action == 'confirm' and set(body) == {'action'}:
                db.execute("""UPDATE study_items SET confirmed_at=coalesce(confirmed_at,?)
                           WHERE user_id=? AND id=?""", (now(), uid, item_id))
                return {'id': item_id}
            if action != 'edit' or set(body) != {'action', 'content'}:
                raise ValidationError('请单独保存或确认草稿')
            content = text(body, 'content', 16000)
            validate_draft(content, payload['sources'])
            if content == payload['content']:
                raise ValidationError('草稿未修改')
            payload.update(content=content, author='student')
            return {'id': self._insert(db, uid, row['course_id'], 'draft', record, row['title'],
                                       row['version'] + 1, payload)}

    @staticmethod
    def _submit(db, uid, item_id, questions, body):
        answers = body.get('answers')
        attempt = text(body, 'attemptId', 36)
        if (set(body) != {'action', 'attemptId', 'answers'} or not re.fullmatch('[a-f0-9-]{36}', attempt)
                or not isinstance(answers, list) or len(answers) != len(questions)
                or any(a not in ('A', 'B', 'C', 'D') for a in answers)):
            raise ValidationError('请为每一道题选择一个答案')
        prior = db.execute('SELECT answers FROM study_attempts WHERE user_id=? AND item_id=? AND id=?',
                           (uid, item_id, attempt)).fetchone()
        if prior and json.loads(prior[0]) != answers:
            raise ConflictError('本次答卷已经提交，请重新开始练习。')
        if not prior:
            correct = sum(a == q['answer'] for a, q in zip(answers, questions))
            db.execute('INSERT INTO study_attempts VALUES (?,?,?,?,?,?)',
                       (uid, item_id, attempt, now(), json.dumps(answers), correct))
        return {'id': item_id, 'attemptId': attempt}
