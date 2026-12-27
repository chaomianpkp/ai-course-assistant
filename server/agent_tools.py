"""Read-only, course-scoped inputs for the native clients. Never accept file paths."""
import json
from contextlib import closing
from datetime import datetime, timedelta, timezone

from server.domain import ValidationError
from server.pdf_text import page_texts

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None


def fields(row, names):
    return {key: row[key] for key in names.split() if key in row}


def number(args, key, default, low, high):
    value = args.get(key, default)
    if type(value) is not int or not low <= value <= high:
        raise ValidationError(f'{key} 超出范围')
    return value


def file_text(store, user, item, args):
    file_id = args.get('fileId')
    entry = next((f for f in item['files'] if f['id'] == file_id), None)
    if not entry:
        raise ValidationError('请从本条资料选择附件')
    start = number(args, 'page', 1, 1, 100000)
    pages = store.pages_of(user, item['id'], file_id)['pages']
    if entry['filename'].lower().endswith('.pdf'):
        if entry['size'] > 24 * 1024 * 1024:
            raise ValidationError('该 PDF 超过本地文本解析上限 24 MiB，请先拆分')
        path, _, _ = store.open_file(user, item['id'], file_id)
        try:
            if PdfReader is not None:
                with path.open('rb') as stream:
                    reader = PdfReader(stream)
                    total = len(reader.pages)
                    value = reader.pages[start-1].extract_text() if start <= total else ''
                pages = [{'page': start, 'text': value}]
            else:
                pages = [{'page': i, 'text': value} for i, value in enumerate(page_texts(path.read_bytes()), 1)]
                total = len(pages)
        except Exception:
            raise ValidationError('无法提取 PDF 正文，请核对原件') from None
    else:
        total = len(pages)
    selected = [p for p in pages if p['page'] == start]
    if not selected or not selected[0]['text'].strip():
        raise ValidationError('该页没有可提取文字，可能为图片、未支持的格式或超出页数')
    return {'title': entry['filename'], 'page': start, 'pages': total,
            'text': selected[0]['text'][:8000], 'recordId': item['id'], 'fileId': file_id}


def query(repo, store, user, course, name, args):
    """Return bounded, independently attributable excerpts from just one course."""
    cid = course['id']
    term = args.get('query', '')
    if not isinstance(term, str) or len(term) > 120:
        raise ValidationError('关键词最长 120 字')
    term = term.casefold().strip()
    offset = number(args, 'offset', 0, 0, 1000000)
    if name == 'list_courses':
        return [dict(course, title=course['name'], beijingTime=datetime.now(
            timezone(timedelta(hours=8))).isoformat(timespec='minutes'))]
    if name == 'search_transcripts':
        results = []
        with closing(repo.connect()) as db:
            rows = db.execute('SELECT id, data FROM replays WHERE user_id=? AND course_id=? ORDER BY created_at DESC,id',
                              (user, cid))
            for rid, data in rows:
                replay = json.loads(data)
                for cue in replay['cues']:
                    value = cue.get('text', '')
                    if not value or term not in value.casefold():
                        continue
                    if offset:
                        offset -= 1
                        continue
                    results.append(dict(title=replay['title'], replayId=rid, start=cue['start'],
                                        end=cue['end'], text=value[:900]))
                    if len(results) == 10:
                        return results
        return results
    group = {'get_schedule': 'schedules', 'list_assignments': 'deadlines', 'get_deadlines': 'deadlines',
             'search_materials': 'materials', 'read_material': 'materials', 'get_announcements': 'materials'}.get(name)
    if not group:
        raise ValidationError('不支持的工具')
    catalog = repo.catalog(user)
    rows = [r for r in catalog[group] if r['courseId'] == cid]
    if group == 'schedules':
        def priority(r):
            title = r['source']['title']
            return 2 if title == '手动补充' else int(title.startswith('北大门户'))

        slots = {(r['weekday'], r['startTime']): r for r in sorted(rows, key=priority)}
        rows = [slots[k] for k in sorted(slots)]
    if group == 'deadlines':
        known = {(r['source']['url'], r['source']['locator']) for r in rows}
        rows += [r for r in catalog['materials'] if r['courseId'] == cid and r['category'] == '作业要求'
                 and (r['source']['url'], r['source']['locator']) not in known and not r.get('dueInfo', {}).get('due')]
        rows.sort(key=lambda r: (datetime.fromisoformat(r['due'].replace('Z','+00:00')).timestamp()
                                  if r.get('due') else float('inf'), r['id']))
    if name == 'get_announcements':
        rows = [r for r in rows if r['category'] == '课程通知']
    if name == 'read_material':
        row = next((r for r in rows if r['id'] == args.get('recordId')), None)
        if not row:
            raise ValidationError('资料不在当前课程中')
        store.attach(user, [row])
        if args.get('fileId'):
            return [file_text(store, user, row, args)]
        return [dict(title=row['title'], recordId=row['id'], text=row['content'][offset:offset+6500],
                     length=len(row['content']), files=[fields(f, 'id filename pageCount') for f in row['files'][:40]])]
    results = []
    for row in rows:
        value = row.get('content') or row.get('requirements') or row.get('rawText') or ''
        index = value.casefold().find(term)
        if index < 0 and term not in row['title'].casefold():
            continue
        if offset:
            offset -= 1
            continue
        excerpt = fields(row, 'title due submissionStatus manual submission weekday startTime endTime location periods category')
        excerpt['recordId'] = row['id']
        excerpt['text'] = value[max(0, index-100):max(0, index-100)+650]
        if group == 'deadlines':
            excerpt['localChecked'] = bool(row.get('done'))
            excerpt['submissionStatus'] = row.get('submissionStatus', 'unknown')
        if row.get('dueInfo'):
            excerpt['dueInfo'] = fields(row['dueInfo'], 'conflict note activityDay')
        if group == 'deadlines' and not row.get('manual'):
            match = next((m for m in catalog['materials'] if m['courseId'] == cid and
                          m['source']['url'] == row['source']['url'] and
                          m['source']['locator'] == row['source']['locator']), None)
            if match:
                excerpt.update(recordId=match['id'], text=match['content'][:650])
        results.append(excerpt)
        if len(results) == 10:
            break
    return results
