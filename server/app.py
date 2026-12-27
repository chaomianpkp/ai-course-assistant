"""Course API and production SPA server. Python 3.10+, standard library only."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import socket
import shlex
import sys
import tempfile
from http.cookies import CookieError, SimpleCookie
from urllib.parse import urlsplit, unquote, parse_qs, quote

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server.agent import CourseAgent
from server.auth import Accounts, AuthError, COOKIE_NAME, session_cookie
from server.deployment import Deployment
from server.domain import ConflictError, CourseImport, ValidationError
from server.material_files import MaterialStore, MAX_COURSE_BYTES
from server.repository import CourseRepository
from server.replays import ReplayRepository, ReplayService, QueueFullError
from server.subtitles import parse_replay
from server.summarizers import GenerationError
from server.ai_settings import AISettings
from server.ai_services import Services
from server.speech import LocalSpeech, MAX_MEDIA_BYTES, MAX_WAV_BYTES, SpeechUnavailable

ROOT = Path(__file__).resolve().parents[1]
MAX_BODY = 2 * 1024 * 1024


def handler_for(repository, dist=ROOT / 'dist', replay_service=None, ai_settings=None, speech=None, accounts=None, deployment=None):
    materials = MaterialStore(repository.path, ROOT)
    service = replay_service or ReplayService(ReplayRepository(repository))
    service.materials = materials
    accounts = accounts or Accounts(repository)
    settings = ai_settings or AISettings(Path(repository.path).with_name('ai-config.json'), service)
    services = Services(repository, settings, shared=bool(deployment))
    agent = CourseAgent(repository, materials, services)
    replays = service.repository
    speech = speech or LocalSpeech()
    index = dist / 'index.html'
    entry = re.search(r'src="(/assets/[^"]+\.js)"', index.read_text(encoding='utf-8')) if index.is_file() else None
    build = entry[1] if entry else ''
    class Handler(BaseHTTPRequestHandler):
        server_version = 'KejiLocal/0.3'
        replay_service = service

        def setup(self):
            super().setup()
            self.connection.settimeout(180)

        def parse_request(self):
            if not super().parse_request():
                return False
            if deployment and not deployment.permits(self.headers, self.command, urlsplit(self.path).path):
                self.json_response(403, {'error': '服务器未开放此操作，或请求来源不匹配'})
                return False
            return True

        def cookie(self, token):
            value = session_cookie(token) if token else session_cookie('', 0)
            return value + ('; Secure' if deployment and deployment.secure else '')

        def json_response(self, status, data, headers=()):
            body = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            for name, value in headers:
                self.send_header(name, value)
            self.allow_course_page()
            self.end_headers()
            self.wfile.write(body)
            if status in (401, 403) and self.command in ('POST', 'PATCH'):
                # Windows can reset a closed socket with an unread upload before the
                # client sees the rejection. Finish the response first, then discard
                # at most one small pending packet without parsing it or waiting for EOF.
                self.close_connection = True
                try:
                    self.wfile.flush()
                    self.connection.shutdown(socket.SHUT_WR)
                    self.connection.settimeout(0.1)
                    self.connection.recv(65536)
                except OSError:
                    pass

        def allow_course_page(self):
            origin = self.headers.get('Origin')
            path = urlsplit(self.path).path
            if origin == 'https://course.pku.edu.cn' and re.fullmatch(r'/api/records/[a-f0-9]{24}/files', path):
                self.send_header('Access-Control-Allow-Origin', origin)
                self.send_header('Access-Control-Allow-Private-Network', 'true')
                self.send_header('Vary', 'Origin')

        def do_OPTIONS(self):
            origin = self.headers.get('Origin')
            path = urlsplit(self.path).path
            if origin == 'https://course.pku.edu.cn' and re.fullmatch(r'/api/records/[a-f0-9]{24}/files', path):
                self.send_response(204)
                self.send_header('Access-Control-Allow-Origin', origin)
                self.send_header('Access-Control-Allow-Private-Network', 'true')
                self.send_header('Access-Control-Allow-Methods', 'POST, OPTIONS')
                self.send_header('Access-Control-Allow-Headers', 'Content-Type, X-Keji-Key, X-Keji-Filename, X-Keji-Type, X-Keji-Source')
                self.send_header('Access-Control-Max-Age', '600')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            self.send_response(403)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def do_GET(self):
            try:
                self.get_response()
            except KeyError as error:
                self.json_response(404, {'error': str(error).strip("'")})
            except AuthError as error:
                self.json_response(error.status, {'error': error.message})
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                self.json_response(500, {'error': '读取失败，请稍后重试'})

        def get_response(self):
            path = urlsplit(self.path).path
            if path == '/api/health':
                if deployment:
                    return self.json_response(200, {'status': 'ok', 'mode': 'server', 'build': build})
                return self.json_response(200, {'status': 'ok', 'mode': 'local-single-user', 'build': build, 'pid': os.getpid()})
            if not deployment and path.startswith('/api/') and self.headers.get('Host','') not in {f'{h}:{self.server.server_port}' for h in ('127.0.0.1','localhost')}:
                return self.json_response(403, {'error':'只允许本机域名访问'})
            if path.startswith('/api/'):
                if path.startswith('/api/admin/'):
                    self.require_admin()
                    if path == '/api/admin/users':
                        return self.json_response(200, {'users': accounts.students()})
                    if path == '/api/admin/orphans':
                        return self.json_response(200, {'orphans': accounts.orphans()})
                    return self.json_response(404, {'error': '接口不存在'})
                self.require_user(allow_admin=path == '/api/auth/me')
            if path == '/api/auth/me':
                return self.json_response(200, {'user': dict(self.user, shared=True) if deployment else self.user})
            if path == '/api/connector':
                origin = self.headers.get('Origin')
                if origin and origin not in {f'http://127.0.0.1:{self.server.server_port}', 'http://127.0.0.1:5173', f'http://localhost:{self.server.server_port}', 'http://localhost:5173'}:
                    return self.json_response(403, {'error':'连接码只能在本机课迹页面查看'})
                return self.json_response(200, {'pairingCode': accounts.connector_key(self.session_token())})
            if path == '/api/materials/storage':
                return self.json_response(200, materials.status(self.user['id']))
            if path == '/api/catalog/revision':
                return self.json_response(200, {'revision': repository.revision(self.user['id']), 'userId': self.user['id']})
            if path == '/api/study':
                return self.json_response(200, {'items': agent.study.list(self.user['id'])})
            study = re.fullmatch(r'/api/study/([a-f0-9]{24})', path)
            if study:
                return self.json_response(200, agent.study.detail(self.user['id'], study[1]))
            if path == '/api/catalog':
                user = self.user['id']
                revision = repository.revision(user)
                catalog = repository.catalog(user)
                catalog['revision'] = revision
                materials.attach(user, catalog['materials'])
                return self.json_response(200, dict(catalog, tasks=replays.tasks(user), replays=replays.list(user)))
            match = re.fullmatch(r'/api/records/([a-f0-9]{24})/files/([a-f0-9]{24})/pages', path)
            if match:
                return self.json_response(200, materials.pages_of(self.user['id'], *match.groups()))
            match = re.fullmatch(r'/api/records/([a-f0-9]{24})/files/([a-f0-9]{24})', path)
            if match:
                target, media_type, filename = materials.open_file(self.user['id'], *match.groups())
                payload = target.read_bytes()
                self.send_response(200)
                self.send_header('Content-Type', media_type)
                self.send_header('Content-Length', str(len(payload)))
                self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + quote(filename))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.end_headers()
                self.wfile.write(payload)
                return
            if path == '/api/capabilities':
                return self.json_response(200, dict(services.capabilities(self.user['id'], service.capabilities()), audioTranscription=speech.status()['ready']))
            if path == '/api/speech':
                return self.json_response(200, speech.status())
            if path == '/api/settings/ai':
                return self.json_response(200, services.status(self.user['id']))
            if path == '/api/replays':
                return self.json_response(200, {'replays': replays.list(self.user['id'])})
            match = re.fullmatch(r'/api/replays/([a-f0-9]{24})/frames/(f[0-9]{5})', path)
            if match:
                image = replays.frame(self.user['id'], *match.groups())
                self.send_response(200)
                self.send_header('Content-Type', 'image/jpeg')
                self.send_header('Content-Length', str(len(image)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.end_headers()
                self.wfile.write(image)
                return
            match = re.fullmatch(r'/api/replays/([a-f0-9]{24})', path)
            if match:
                return self.json_response(200, replays.get(self.user['id'], match[1]))
            match = re.fullmatch(r'/api/replays/([a-f0-9]{24})/versions/([1-9][0-9]*)', path)
            if match:
                return self.json_response(200, replays.version(self.user['id'], match[1], int(match[2])))
            match = re.fullmatch(r'/api/jobs/([a-f0-9]{32})', path)
            if match:
                return self.json_response(200, replays.job(self.user['id'], match[1]))
            match = re.fullmatch(r'/api/records/([a-f0-9]{24})/history', path)
            if match:
                return self.json_response(200, {'versions': repository.history(self.user['id'], match[1])})
            if path.startswith('/api/'):
                return self.json_response(404, {'error': '接口不存在'})
            target = (dist / unquote(path).lstrip('/')).resolve()
            if not target.is_relative_to(dist.resolve()):
                return self.json_response(404, {'error': '文件不存在'})
            if not target.is_file():
                if '.' in Path(path).name:
                    return self.json_response(404, {'error': '文件不存在'})
                target = dist / 'index.html'
            if not target.is_file():
                return self.json_response(503, {'error': '尚未构建前端，请先运行 npm run build；开发时打开5173端口'})
            body = target.read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', mimetypes.guess_type(target.name)[0] or 'application/octet-stream')
            self.send_header('Content-Length', str(len(body)))
            if target.name == 'index.html':
                self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(body)

        def session_token(self):
            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get('Cookie', ''))
            except CookieError:
                return ''
            return cookie[COOKIE_NAME].value if COOKIE_NAME in cookie else ''

        def require_user(self, allow_admin=False):
            self.user = accounts.user_for_token(self.session_token())
            if self.user is None:
                raise AuthError(401, '请先登录')
            if self.user.get('isAdmin') and not allow_admin:
                raise AuthError(403, '管理员不能访问课程数据')

        def require_admin(self):
            self.require_user(allow_admin=True)
            if not self.user.get('isAdmin'):
                raise AuthError(403, '仅管理员可操作')

        def check_request(self, extension=False):
            if deployment:
                # Host and Origin have already been checked for every method.
                if extension:
                    raise AuthError(403, '服务器不接受本机扩展连接码')
                return
            allowed = {f'http://{host}:{port}' for host in ('localhost', '127.0.0.1')
                       for port in (5173, self.server.server_port)}
            host = self.headers.get('Host', '')
            if host not in {f'{h}:{self.server.server_port}' for h in ('localhost', '127.0.0.1')}:
                raise ValidationError('只允许本机访问')
            origin = self.headers.get('Origin')
            if extension:
                user = accounts.user_for_connector(self.headers.get('X-Keji-Key', ''))
                if user is None:
                    raise ValidationError('连接码无效，请从当前课迹页面重新复制')
                # The pairing code stands in for the session, so imports land in that student's account.
                self.user = user
                return user
            if origin and origin not in allowed:
                raise ValidationError('不允许此来源写入')
            return None

        def stream_upload(self, maximum):
            self.check_request()
            if self.headers.get_content_type() != 'application/octet-stream':
                raise ValidationError('请使用 application/octet-stream')
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= maximum:
                    raise ValueError()
            except ValueError:
                raise ValidationError('请求体不完整或超过允许大小') from None
            runtime = ROOT / '.runtime'
            runtime.mkdir(exist_ok=True)
            descriptor, name = tempfile.mkstemp(prefix='speech-upload-', dir=runtime)
            remaining = length
            try:
                with os.fdopen(descriptor, 'wb') as stored:
                    while remaining:
                        block = self.rfile.read(min(1024 * 1024, remaining))
                        if not block:
                            raise ValidationError('请求体不完整或超过允许大小')
                        stored.write(block)
                        remaining -= len(block)
            except Exception:
                Path(name).unlink(missing_ok=True)
                raise
            return Path(name)

        def read_payload(self, content_type, maximum, extension=False):
            self.check_request(extension)
            if self.headers.get_content_type() != content_type:
                raise ValidationError('请使用 ' + content_type)
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= maximum:
                    raise ValueError()
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise ValueError()
                return raw
            except ValueError:
                raise ValidationError('请求体不完整或超过允许大小') from None

        def read_body(self, extension=False, maximum=MAX_BODY):
            raw = self.read_payload('application/json', maximum, extension)
            try:
                return json.loads(raw.decode('utf-8'))
            except (ValueError, UnicodeDecodeError):
                raise ValidationError('JSON格式无效或请求体超过允许大小')

        def do_POST(self):
            try:
                endpoint = urlsplit(self.path).path
                if endpoint in ('/api/agent', '/api/agent/native'):
                    body = self.read_body(maximum=96000)
                    if not isinstance(body, dict):
                        raise ValidationError('请求格式无效')
                    if deployment and (body.get('action') == 'pair' or body.get('provider') not in (None, 'api')):
                        raise AuthError(403, '服务器不支持本机客户端配对')
                    if endpoint.endswith('/native'):
                        if self.headers.get('Origin') or self.headers.get('Cookie'):
                            raise ValidationError('本接口只供本机客户端连接')
                        result = agent.native(self.headers.get('X-Keji-Agent', ''), body)
                    else:
                        self.require_user()
                        result = agent.browser(self.user['id'], self.session_token(), body, self.server.server_port)
                        if result.get('code'):
                            # Only the fixed launcher path and public port. Never put the code in argv.
                            argv = [sys.executable, str(ROOT / 'tools' / 'keji_agent.py'),
                                    result['provider'], '--port', str(self.server.server_port)]
                            if os.name == 'nt':
                                result['command'] = '& ' + ' '.join("'" + a.replace("'", "''") + "'" for a in argv)
                            else:
                                result['command'] = shlex.join(argv)
                    return self.json_response(200, result)
                if endpoint in ('/api/auth/register', '/api/auth/login'):
                    body = self.read_body()
                    if endpoint.endswith('/register'):
                        return self.json_response(201, {'user': accounts.register(body)})
                    user, token = accounts.login(body)
                    return self.json_response(200, {'user': user}, [('Set-Cookie', self.cookie(token))])
                if endpoint == '/api/settings/teaching':
                    self.require_user()
                    if self.headers.get('Origin') != 'http://' + self.headers.get('Host', ''):
                        raise AuthError(403, '请在本机课迹页面管理教学网账号')
                    body = self.read_body(maximum=4096)
                    return self.json_response(200, accounts.teaching_login(self.session_token(), body))
                if endpoint == '/api/auth/logout':
                    self.check_request()
                    accounts.logout(self.session_token())
                    return self.json_response(200, {'ok': True}, [('Set-Cookie', self.cookie(''))])
                if endpoint.startswith('/api/admin/'):
                    self.require_admin()
                    match = re.fullmatch(r'/api/admin/users/([a-f0-9]{24})/(email|reset|delete)', endpoint)
                    orphan = re.fullmatch(r'/api/admin/orphans/([a-f0-9]{24})/delete', endpoint)
                    if not match and not orphan:
                        return self.json_response(404, {'error': '接口不存在'})
                    body = self.read_body(maximum=4096)
                    target = (match or orphan)[1]
                    paths = materials.paths_of(target)
                    result = accounts.delete_orphan(target) if orphan else accounts.manage_student(target, match[2], body)
                    if result['dataDeleted']:
                        materials.remove_files(target, paths)
                        materials.forget_directory(target)
                    return self.json_response(200, {'ok': True})
                if endpoint == '/api/speech/transcribe':
                    self.require_user()
                    raw = self.read_payload('audio/wav', MAX_WAV_BYTES)
                    language = parse_qs(urlsplit(self.path).query).get('language', ['auto'])[0]
                    return self.json_response(200, {'cues': speech.transcribe(raw, language)})
                if endpoint == '/api/speech/media':
                    self.require_user()
                    self.connection.settimeout(900)
                    uploaded = self.stream_upload(MAX_MEDIA_BYTES)
                    try:
                        return self.json_response(200, speech.prepare_media(uploaded))
                    finally:
                        uploaded.unlink(missing_ok=True)
                media = re.fullmatch(r'/api/speech/media/([0-9a-f]{32})/transcribe', endpoint)
                if media:
                    self.require_user()
                    self.check_request()
                    self.connection.settimeout(6 * 60 * 60)
                    query = parse_qs(urlsplit(self.path).query)
                    language = query.get('language', ['auto'])[0]
                    try:
                        start = float(query.get('start', ['0'])[0])
                        end_text = query.get('end', [''])[0]
                        end = None if end_text == '' else float(end_text)
                    except ValueError:
                        raise ValidationError('请提供有效的音轨起点') from None
                    return self.json_response(200, {'cues': speech.transcribe_media(media[1], start, end, language)})
                if endpoint == '/api/materials/storage':
                    self.require_user()
                    return self.json_response(200, materials.set_directory(self.user['id'], self.read_body()))
                stored = re.fullmatch(r'/api/records/([a-f0-9]{24})/files', endpoint)
                if stored and self.headers.get_content_type() == 'application/octet-stream':
                    raw = self.read_payload('application/octet-stream', MAX_COURSE_BYTES, extension=True)
                    filename = unquote(self.headers.get('X-Keji-Filename', '') or '')
                    source = self.headers.get('X-Keji-Source', '') or ''
                    result = materials.save_bytes(self.user['id'], stored[1], filename, raw, source, self.headers.get('X-Keji-Type', ''))
                    return self.json_response(200 if result['duplicate'] else 201, result)
                if stored:
                    extension = self.headers.get('X-Keji-Key') is not None
                    if not extension:
                        self.require_user()
                    body = self.read_body(extension=extension, maximum=29 * 1024 * 1024)
                    result = materials.save(self.user['id'], stored[1], body)
                    return self.json_response(200 if result['duplicate'] else 201, result)
                attach = re.fullmatch(r'/api/replays/([a-f0-9]{24})/captions', endpoint)
                if endpoint != '/api/blackboard/imports':
                    self.require_user()
                body = self.read_body(extension=endpoint == '/api/blackboard/imports',
                                      maximum=32 * 1024 * 1024 if attach or endpoint in ('/api/replays', '/api/replays/preview') else MAX_BODY)
                if attach:
                    result = replays.attach_captions(self.user['id'], attach[1], body)
                    return self.json_response(200 if result['duplicate'] else 201, result)
                if endpoint == '/api/settings/ai':
                    result = services.update(self.user['id'], body)
                    if body.get('action') in ('configure', 'unlink'):
                        agent.disconnect_profile(self.user['id'], body['provider'])
                    return self.json_response(200, result)
                if endpoint in ('/api/settings/ai/test', '/api/settings/ai/models'):
                    return self.json_response(200, settings.probe(body, models=endpoint.endswith('/models')))
                if endpoint == '/api/courses':
                    return self.json_response(201, repository.create_course(self.user['id'], body))
                if endpoint == '/api/homework':
                    return self.json_response(201, repository.save_homework(self.user['id'], body))
                if endpoint == '/api/replays/preview':
                    replay = parse_replay(body)
                    return self.json_response(200, {'cueCount': len(replay['cues']), 'duration': replay['duration'],
                                                    'sample': replay['cues'][:5]})
                if endpoint == '/api/replays':
                    result = replays.import_replay(self.user['id'], body)
                    return self.json_response(200 if result['duplicate'] else 201, result)
                if endpoint == '/api/replays/merge':
                    result = replays.merge(self.user['id'], body)
                    return self.json_response(200 if result['duplicate'] else 201, result)
                match = re.fullmatch(r'/api/replays/([a-f0-9]{24})/(jobs|tasks)', endpoint)
                if match:
                    if not isinstance(body, dict):
                        raise ValidationError('请求必须是 JSON 对象')
                    if match[2] == 'jobs':
                        return self.json_response(202, service.submit(self.user['id'], match[1], body.get('provider'), body.get('modalities'), body.get('materialFile'), override=services.replay(self.user['id'], body)))
                    return self.json_response(200, replays.confirm_task(self.user['id'], match[1], body))
                if endpoint not in ('/api/imports', '/api/blackboard/imports'):
                    return self.json_response(404, {'error': '接口不存在'})
                if endpoint == '/api/blackboard/imports':
                    from server.blackboard import validate_collection
                    validate_collection(body)
                bundle = CourseImport.parse(body)
                return self.json_response(200, repository.save_import(self.user['id'], bundle))
            except ValidationError as error:
                return self.json_response(400, {'error': str(error)})
            except AuthError as error:
                return self.json_response(error.status, {'error': error.message})
            except KeyError as error:
                return self.json_response(404, {'error': str(error).strip("'")})
            except QueueFullError as error:
                return self.json_response(429, {'error': str(error)})
            except SpeechUnavailable as error:
                return self.json_response(503, {'error': str(error)})
            except ConflictError as error:
                return self.json_response(409, {'error': str(error)})
            except GenerationError as error:
                return self.json_response(502, {'error': str(error), 'code': error.code})
            except Exception:
                if endpoint.startswith('/api/settings/ai'):
                    return self.json_response(500, {'error': 'AI 设置操作失败，请检查本地服务后重试；原配置保持不变。'})
                return self.json_response(500, {'error': '保存失败，本次导入未完成，请稍后重试'})

        def do_PATCH(self):
            try:
                path = urlsplit(self.path).path
                self.require_user()
                summary_match = re.fullmatch(r'/api/replays/([a-f0-9]{24})/summary', path)
                body = self.read_body()
                homework = re.fullmatch(r'/api/homework/([a-f0-9]{24})', path)
                study = re.fullmatch(r'/api/study/([a-f0-9]{24})', path)
                if study:
                    return self.json_response(200, agent.study.update(self.user['id'], study[1], body))
                if homework:
                    return self.json_response(200, repository.save_homework(self.user['id'], body, homework[1]))
                if summary_match:
                    if not isinstance(body, dict) or type(body.get('baseVersion')) is not int or body['baseVersion'] < 1:
                        raise ValidationError('编辑需要提供有效的原版本号')
                    return self.json_response(200, replays.save_result(self.user['id'], summary_match[1], body, 'manual', expected_version=body['baseVersion']))
                match = re.fullmatch(r'/api/(deadlines|tasks)/([a-f0-9]{24})', path)
                if not match:
                    return self.json_response(404, {'error': '接口不存在'})
                if not isinstance(body, dict) or type(body.get('done')) is not bool:
                    raise ValidationError('done 必须是布尔值')
                setter = repository.set_done if match[1] == 'deadlines' else replays.set_task_done
                return self.json_response(200, setter(self.user['id'], match[2], body['done']))
            except ValidationError as error:
                return self.json_response(400, {'error': str(error)})
            except AuthError as error:
                return self.json_response(error.status, {'error': error.message})
            except KeyError:
                return self.json_response(404, {'error': '记录不存在'})
            except ConflictError as error:
                return self.json_response(409, {'error': str(error)})
            except Exception:
                return self.json_response(500, {'error': '状态保存失败，请稍后重试'})

        def do_DELETE(self):
            try:
                self.require_user()
                self.check_request()
                match = re.fullmatch(r'/api/speech/media/([0-9a-f]{32})', urlsplit(self.path).path)
                if not match:
                    return self.json_response(404, {'error': '接口不存在'})
                speech.discard_media(match[1])
                self.send_response(204)
                self.send_header('Content-Length', '0')
                self.end_headers()
            except ValidationError as error:
                return self.json_response(400, {'error': str(error)})
            except AuthError as error:
                return self.json_response(error.status, {'error': error.message})
            except Exception:
                return self.json_response(500, {'error': '音轨清理失败'})

        def log_message(self, format, *args):
            # Never log request bodies or imported course content.
            pass
    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--bind', default=os.getenv('KEJI_BIND') or '127.0.0.1')
    parser.add_argument('--port', type=int, default=os.getenv('KEJI_PORT') or '8765')
    parser.add_argument('--public-origin', default=os.getenv('KEJI_PUBLIC_ORIGIN') or '')
    parser.add_argument('--db', default=os.environ.get('KEJI_DB_PATH') or str(ROOT / '.local-data' / 'courses.sqlite3'))
    args = parser.parse_args()
    try:
        deployment = Deployment.parse(args.bind, args.port, args.public_origin)
    except ValueError as error:
        parser.error(str(error))
    if deployment:
        os.umask(0o077)
        if not (ROOT / 'dist/index.html').is_file():
            parser.error('请先运行 npm run build 并部署 dist 目录')
        db = Path(args.db)
        if not db.is_absolute() or db.resolve().is_relative_to(ROOT.resolve()):
            parser.error('服务器模式请用 KEJI_DB_PATH 指定项目目录外的绝对数据库路径')
        if any(db.with_name(name).exists() for name in ('agent-local.json', 'ai-config.json', 'materials-dir.json')):
            parser.error('服务器数据目录不能混用本机客户端、模型或资料目录配置')
    try:
        repository = CourseRepository(args.db)
    except RuntimeError as error:
        raise SystemExit(str(error))
    service = ReplayService(ReplayRepository(repository))
    handler = handler_for(repository, replay_service=service, deployment=deployment)
    server = ThreadingHTTPServer((args.bind, args.port), handler)
    address = deployment.origin if deployment else f'http://127.0.0.1:{args.port}'
    print(('课迹服务：' if deployment else '课迹本地服务：') + address, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        service.close()

if __name__ == '__main__':
    main()
