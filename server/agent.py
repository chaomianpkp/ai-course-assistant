"""Short-lived room between an authenticated browser session and a local native client."""
from contextlib import closing
from pathlib import Path
import re
from copy import deepcopy
import secrets
import threading
import time

from server.agent_tools import query
from server import local_agent
from server.ai_services import api_turn
from server.auth import digest_token
from server.study import INSTRUCTIONS, StudyStore, assignment_context
from server.domain import ValidationError, ConflictError, text

SKILLS = ('course-qa', 'homework-assistant', 'exam-preparation', 'lecture-summary', 'deadline-check')
TOOLS = ('list_courses', 'get_schedule', 'get_deadlines', 'list_assignments', 'get_announcements',
         'search_materials', 'read_material', 'search_transcripts')
ACTIVE = ('queued', 'working')


def latest(room):
    return room['turns'][-1] if room['turns'] else None


def request_info(room, turn):
    instructions = (Path(__file__).parent / 'agent_skills' / turn['skill'] / 'SKILL.md').read_text(encoding='utf8')
    if turn.get('product'):
        instructions += '\n本轮交付要求：' + INSTRUCTIONS[turn['product']]
    previous = [{'question': t['question'], 'answer': t['answer'][:1600]} for t in room['turns'][-5:-1]
                if t['state'] == 'done']
    return dict(turn=turn['id'], question=turn['question'], course=room['course']['name'], product=turn.get('product', ''),
                context=turn['context'], instructions=instructions, previous=previous)


class CourseAgent:
    def __init__(self, repo, store, services):
        self.services = services
        self.repo, self.store = repo, store
        self.study = StudyStore(repo)
        self.lock = threading.RLock()
        self.rooms = {}

    def disconnect_profile(self, uid, provider):
        with self.lock:
            for room in self.rooms.values():
                if room['uid'] == uid and room['provider'] == provider and room.get('profile'):
                    room.update(key=None, code=None, profile=None)
                    turn = latest(room)
                    if turn and turn['state'] in ACTIVE:
                        turn['state'] = 'cancelled'

    def prune(self):
        now = time.time()
        for sid, room in list(self.rooms.items()):
            if room['expires'] <= now:
                del self.rooms[sid]
                continue
            t = latest(room)
            if t and t['state'] in ACTIVE and now - t['started'] > 600:
                t.update(state='failed', error='本轮等待超时，请检查终端再重试。')

    def _ask(self, room, body, port):
        uid = room['uid']
        if body.get('skill') not in SKILLS:
            raise ValidationError('请选择助手任务')
        context = {}
        product = body.get('product', '')
        if product not in ('', 'draft', 'outline', 'quiz'):
            raise ValidationError('请选择有效的学习任务')
        if product and body['skill'] != ('homework-assistant' if product == 'draft' else 'exam-preparation'):
            raise ValidationError('助手任务与生成内容不匹配')
        selected = body.get('recordId')
        if product == 'draft' and not selected:
            raise ValidationError('请先选择一份作业')
        if selected:
            catalog = self.repo.catalog(uid)
            record = next((r for r in catalog['deadlines'] + catalog['materials']
                           if r['courseId'] == body['courseId'] and r['id'] == selected), None)
            if not record:
                raise ValidationError('资料不属于当前课程')
            context = (assignment_context(catalog, record) if product == 'draft' else
                       dict(title=record['title'], recordId=selected, kind=record['kind']))
        room['turns'].append(dict(id=secrets.token_hex(8), skill=body['skill'], started=time.time(),
            context=context, product=product, question=text(body, 'question', 3000), state='queued',
            answer='', log=[], sources={}))
        room['turns'] = room['turns'][-12:]
        if room.get('profile'):
            worker = api_turn if room['provider'] == 'api' else local_agent.run_turn
            threading.Thread(target=worker, daemon=True, args=(
                self, room['profile'], room['provider'], port, room['key'], latest(room)['id'])).start()

    def _study_status(self, room, active, options):
        ready = bool(self.services.settings.config) if active == 'api' else active in options
        result = dict(selected=active, ready=ready)
        if room:
            turn = latest(room)
            task = {k: deepcopy(turn[k]) for k in ('id', 'product', 'state', 'log', 'studyId', 'error') if k in turn}
            task.update(courseId=room['course']['id'], provider=room['provider'],
                        recordId=turn['context'].get('recordId', ''))
            if turn['state'] == 'done' and not turn.get('studyId'):
                task['message'] = turn['answer']
            result['task'] = task
        return result

    def browser(self, uid, session, body, port):
        action = body.get('action')
        study = action in ('generate', 'study-status', 'study-cancel')
        # A single background generation per login, isolated from the interactive chat.
        sid = (digest_token(session), study)
        options = {} if self.services.shared else local_agent.profiles(self.repo.path, uid)
        active = self.services.current(uid)
        available = {'available': list(options)} if options else {}
        if active:
            available['selected'] = active
        profile = None
        if action == 'generate':
            if body.get('product') not in ('draft', 'outline', 'quiz'):
                raise ValidationError('请选择草稿、大纲或模拟卷')
            if not active or body.get('provider') != active:
                raise ValidationError('请先在 AI 服务设置中选择当前服务，或刷新页面确认变更。')
        if action in ('launch', 'generate'):
            provider = body.get('provider')
            if active and provider != active:
                raise ValidationError('AI 服务已切换，请重新打开助手')
            if provider == 'api' and active == 'api':
                profile = self.services.api()
            elif provider in local_agent.PROVIDERS and provider in options:
                profile = local_agent.prepare(provider, options[provider])
            else:
                raise ValidationError('此账号未配置该服务')
        with self.lock:
            self.prune()
            room = self.rooms.get(sid)
            if study and action != 'generate':
                if action == 'study-cancel':
                    if not room or latest(room)['id'] != body.get('turn'):
                        raise ConflictError('任务已经变化，请查看最新进度。')
                    if latest(room)['state'] in ACTIVE:
                        latest(room)['state'] = 'cancelled'
                return self._study_status(room, active, options)
            if action == 'clear':
                self.rooms.pop(sid, None)
                return available
            if profile and provider != 'api' and local_agent.profiles(self.repo.path, uid).get(provider) != options[provider]:
                raise ConflictError('配置已变更，请刷新后重试')
            if action in ('pair', 'launch', 'generate'):
                course = next((c for c in self.repo.catalog(uid)['courses'] if c['id'] == body.get('courseId')), None)
                if not course or (body.get('provider') not in local_agent.PROVIDERS and not (profile and provider == 'api')):
                    raise ValidationError('请先选择课程和客户端')
                if room and not study:
                    raise ConflictError('请先断开当前会话')
                if study:
                    if room and latest(room)['state'] in ACTIVE:
                        raise ConflictError('已有生成任务，请等待完成或取消后再试。')
                    if self.services.current(uid) != active:
                        raise ConflictError('AI 服务已变更，请重新选择。')
                room = dict(uid=uid, course=course, provider=body['provider'], code=secrets.token_hex(8),
                            key=None, expires=time.time()+300, turns=[])
                if profile:
                    room.update(code=None, key=secrets.token_urlsafe(32), expires=time.time()+3600,
                                profile=profile, directory=options.get(provider), choice=active, revision=self.services.settings.revision)
                if study:
                    # The worker's first call to native() waits for this lock. Publish only a valid turn.
                    self._ask(room, body, port)
                    self.rooms[sid] = room
                    return self._study_status(room, active, options)
                self.rooms[sid] = room
            elif action not in ('status', 'ask', 'cancel'):
                raise ValidationError('未知操作')
            if not room:
                if action != 'status':
                    raise ValidationError('连接已过期，请重新配对')
                return available
            t = latest(room)
            if action in ('ask', 'cancel'):
                if body.get('courseId') != room['course']['id'] or not room['key']:
                    raise ValidationError('请核对当前课程和连接状态')
                if action == 'cancel':
                    if t and t['id'] == body.get('turn') and t['state'] in ACTIVE:
                        t['state'] = 'cancelled'
                else:
                    if room.get('profile') and (active != room['choice'] or options.get(room['provider']) != room['directory']
                            or (room['provider'] == 'api' and room['revision'] != self.services.settings.revision)):
                        raise ValidationError('本机配置已变更，请结束会话并重新连接')
                    if t and t['state'] in ACTIVE:
                        raise ConflictError('上一轮仍在进行中')
                    self._ask(room, body, port)
            return dict(**available, local=bool(room.get('profile')),
                        course=room['course'], provider=room['provider'], code=room['code'],
                        connected=bool(room['key']), expires=room['expires'], turns=deepcopy(room['turns']))

    def native(self, auth, body):
        with self.lock:
            self.prune()
            pairing = body.get('name') == 'connect'
            field = 'code' if pairing else 'key'
            if not auth or not auth.isascii():
                raise ValidationError('缺少本机连接凭据')
            match = next(((sid, r) for sid, r in self.rooms.items()
                          if r[field] and secrets.compare_digest(auth, r[field])), None)
            if not match:
                raise ValidationError('连接已过期或已断开')
            sid, room = match
            with closing(self.repo.connect()) as db:
                if not db.execute('SELECT 1 FROM sessions WHERE token_hash=? AND user_id=? AND expires_at>?',
                                  (sid[0], room['uid'], time.time())).fetchone():
                    self.rooms.pop(sid, None)
                    raise ValidationError('请重新登录课迹')
            if pairing:
                if body.get('provider') != room['provider']:
                    raise ValidationError('客户端不匹配')
                room.update(code=None, key=secrets.token_urlsafe(32), expires=time.time()+3600)
                return dict(key=room['key'], course=room['course']['name'])
            name, args = body.get('name'), body.get('args', {})
            if not isinstance(args, dict) or not isinstance(name, str):
                raise ValidationError('工具参数无效')
            t = latest(room)
            if name == 'disconnect':
                room.update(key=None, code=None)
                if latest(room) and latest(room)['state'] in ACTIVE:
                    latest(room)['state'] = 'cancelled'
                return {}
            if name == 'poll':
                return dict(state=t['state'], turn=t['id']) if t else dict(state='idle')
            if not t or t['state'] not in ACTIVE:
                if name == 'get_request':
                    return dict(state='idle')
                return self.stale()
            if name == 'get_request':
                if 'turn' in args and args['turn'] != t['id']:
                    return self.stale()
                t['state'] = 'working'
                return request_info(room, t)
            if t['id'] != args.get('turn'):
                return self.stale()
            if name == 'failed':
                t.update(state='failed', error='自定义 API 未返回有效的工具请求或带来源的答案，请检查模型和连接。'
                         if room['provider'] == 'api' else '客户端未完成本轮，请检查登录、权限、额度和工具连接。')
                return {}
            if name == 'publish_answer':
                answer = text(args, 'answer', 16000)
                refs = set(re.findall(r'\[(S[0-9]+)\]', answer))
                if not refs or not refs.issubset(t['sources']):
                    raise ValidationError('请先查询本轮来源并用 [S1] 等实际返回的编号引用')
                sources = {k:v for k,v in t['sources'].items() if k in refs}
                if t.get('product'):
                    t['studyId'] = self.study.publish(room['uid'], room['course']['id'], t, answer, sources)
                    if t['product'] == 'quiz' and t['studyId']:
                        answer, sources = '模拟卷已保存，交卷后可核对答案和解析。', {}
                t.update(answer=answer, state='done', sources=sources)
                return {'saved': True}
            if len(t['log']) >= 36:
                raise ValidationError('已达本轮调用上限，请整理现有依据')
            if name == 'progress':
                t['log'].append(text(args, 'message', 180))
                return {'received': True}
            if name not in TOOLS:
                raise ValidationError('未开放该工具')
            t['log'].append(name)
        # File reads must not block cancellation, logout or other users.
        rows = query(self.repo, self.store, room['uid'], room['course'], name, args)
        with self.lock:
            if self.rooms.get(sid) is not room or not room['key'] or t is not latest(room) or t['state'] not in ACTIVE:
                return self.stale()
            for row in rows:
                key = 'S' + str(len(t['sources'])+1)
                t['sources'][key] = {k:v for k,v in row.items() if k in (
                    'recordId','fileId','page','title','start','end','replayId','due','submissionStatus',
                    'weekday','startTime','endTime','location','beijingTime','localChecked','dueInfo')}
                t['sources'][key]['excerpt'] = row.get('text','')[:350]
                row['ref'] = key
            return {'items': rows}

    @staticmethod
    def stale():
        raise ValidationError('请求已结束或编号已失效')
