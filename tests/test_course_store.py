import base64
import copy
from contextlib import closing
import io
import json
import zipfile
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen
from http.server import ThreadingHTTPServer
from server.app import ROOT, handler_for
from server.domain import CourseImport, ValidationError
from server.repository import CourseRepository
from support import current_user, login

USER, OTHER = 'student-1', 'student-2'


def fixture():
    source = {'title': '课程作业页', 'url': 'https://course.pku.edu.cn/coursework', 'locator': '第二次作业'}
    return {'course': {'id': 'se', 'name': '软件工程'},
            'materials': [{'title': '第二次作业', 'category': '作业要求', 'content': '完成OOA分析与设计', 'source': source}],
            'deadlines': [{'title': '第二次作业', 'due': '2026-11-24T23:59:00+08:00', 'source': source}]}


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'test.sqlite3'
        self.repo = CourseRepository(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_revision_and_incomplete_sync(self):
        body = fixture()
        from server.material_files import MaterialStore
        MaterialStore(self.path, Path(self.temp.name))
        initial = self.repo.revision(USER)
        other = self.repo.revision(OTHER)
        for status in ['submitted', 'graded', 'unknown']:
            for field in ['materials', 'deadlines']:
                body[field][0]['submissionStatus'] = status
            self.repo.save_import(USER, CourseImport.parse(body))
        self.assertNotEqual(initial, self.repo.revision(USER))
        self.assertEqual(other, self.repo.revision(OTHER))
        catalog = self.repo.catalog(USER)
        for field in ['materials', 'deadlines']:
            self.assertEqual(catalog[field][0]['submissionStatus'], 'graded')
        self.assertFalse(catalog['deadlines'][0]['done'])

    def test_dedup_version_and_student_state_survive_restart(self):
        body = fixture()
        self.assertEqual(self.repo.save_import(USER, CourseImport.parse(body))['inserted'], 2)
        deadline = self.repo.catalog(USER)['deadlines'][0]
        self.repo.set_done(USER, deadline['id'], True)
        self.assertEqual(self.repo.save_import(USER, CourseImport.parse(body))['unchanged'], 2)
        body['materials'][0]['content'] = '更新后的要求'
        self.assertEqual(self.repo.save_import(USER, CourseImport.parse(body))['updated'], 1)
        reopened = CourseRepository(self.path)
        self.assertTrue(reopened.catalog(USER)['deadlines'][0]['done'])
        material = reopened.catalog(USER)['materials'][0]
        self.assertEqual(material['version'], 2)
        self.assertEqual(reopened.history(USER, material['id'])[1]['record']['content'], '完成OOA分析与设计')

    def test_invalid_last_item_does_not_partially_write(self):
        body = fixture()
        body['deadlines'][0]['due'] = '2026-11-24T23:59'
        with self.assertRaises(ValidationError):
            self.repo.save_import(USER, CourseImport.parse(body))
        self.assertEqual(self.repo.catalog(USER)['materials'], [])
        self.assertEqual(self.repo.catalog(USER)['courses'], [])

    def test_database_failure_rolls_back_whole_import(self):
        import sqlite3
        bundle = CourseImport.parse(fixture())
        # Force a constraint failure after the first row, proving rollback.
        bundle.records[1]['id'] = None
        with closing(self.repo.connect()) as db, db:
            db.execute("CREATE TRIGGER reject_invalid BEFORE INSERT ON records WHEN NEW.id IS NULL BEGIN SELECT RAISE(ABORT, 'bad id'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.repo.save_import(USER, bundle)
        self.assertEqual(self.repo.catalog(USER)['materials'], [])
        self.assertEqual(self.repo.catalog(USER)['courses'], [])

    def test_source_urls_and_duplicates_rejected(self):
        for url in ['javascript:alert(1)', 'file:///etc/passwd', 'https://user:password@example.org/', 'https://example.org/?token=secret']:
            body = fixture()
            body['materials'][0]['source']['url'] = url
            with self.subTest(url=url), self.assertRaises(ValidationError):
                CourseImport.parse(body)
        body = fixture()
        body['materials'].append(copy.deepcopy(body['materials'][0]))
        with self.assertRaises(ValidationError): CourseImport.parse(body)

    def test_schedule_validation_versions_and_restart(self):
        body=fixture()
        row={'title':'上课安排','weekday':4,'startTime':'09:00','endTime':'10:50','periods':'7~8','location':'示例教室A','rawText':'时间：星期四7~8节（09:00~10:50） 地点：示例教室A','note':'周次待核对','source':{'url':'https://course.pku.edu.cn/info','title':'课程信息','locator':'schedule'}}
        body['schedules']=[row]
        self.assertEqual(self.repo.save_import(USER, CourseImport.parse(body))['inserted'],3)
        self.assertEqual(self.repo.save_import(USER, CourseImport.parse(body))['unchanged'],3)
        for field,value in [('weekday',True),('weekday',8),('startTime','25:00'),('endTime','08:00')]:
            invalid=copy.deepcopy(body);invalid['schedules'][0][field]=value
            with self.subTest(field=field,value=value),self.assertRaises(ValidationError): CourseImport.parse(invalid)
        row['location']='示例教室B'
        self.assertEqual(self.repo.save_import(USER, CourseImport.parse(body))['updated'],1)
        reopened=CourseRepository(self.path);schedule=reopened.catalog(USER)['schedules'][0]
        self.assertEqual(schedule['location'],'示例教室B')
        self.assertEqual(reopened.history(USER, schedule['id'])[1]['record']['location'],'示例教室A')
        with self.assertRaises(KeyError):reopened.set_done(USER, schedule['id'],True)

    def test_cannot_mark_a_material_as_done(self):
        self.repo.save_import(USER, CourseImport.parse(fixture()))
        material = self.repo.catalog(USER)['materials'][0]
        with self.assertRaises(KeyError): self.repo.set_done(USER, material['id'], True)


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.repo = CourseRepository(Path(cls.temp.name) / 'test.sqlite3')
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), handler_for(cls.repo, Path(cls.temp.name)))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.session = login(cls.base)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.server.RequestHandlerClass.replay_service.close()
        cls.temp.cleanup()

    def request(self, path, data=None, method=None, headers=None):
        request = Request(self.base + path, data=json.dumps(data).encode() if data is not None else None,
                          method=method, headers={'Content-Type': 'application/json', **self.session, **(headers or {})})
        try:
            with urlopen(request) as result: return result.status, json.load(result)
        except HTTPError as e:
            with e: return e.code, json.load(e)

    def test_api_import_read_and_complete(self):
        self.assertEqual(self.request('/api/imports', fixture(), 'POST')[0], 200)
        status, catalog = self.request('/api/catalog')
        self.assertEqual(status, 200)
        deadline = catalog['deadlines'][0]
        self.assertEqual(self.request('/api/deadlines/' + deadline['id'], {'done': True}, 'PATCH')[0], 200)
        self.assertTrue(self.request('/api/catalog')[1]['deadlines'][0]['done'])
        self.assertEqual(self.request('/api/deadlines/' + deadline['id'], {'done': 'false'}, 'PATCH')[0], 400)

    def test_reject_cross_origin_and_malformed_json(self):
        self.assertEqual(self.request('/api/imports', fixture(), 'POST', {'Content-Type': 'application/json', 'Origin': 'https://other.example'})[0], 400)
        self.assertEqual(self.request('/api/imports', fixture(), 'POST', {'Content-Type': 'text/plain'})[0], 400)
        self.assertEqual(self.request('/api/imports', [], 'POST')[0], 400)

    def test_extension_requires_live_pairing_code(self):
        self.assertEqual(self.request('/api/blackboard/imports', fixture(), 'POST', {'Content-Type':'application/json','Origin':'chrome-extension://test'})[0],400)
        key=self.request('/api/connector')[1]['pairingCode']
        self.assertEqual(self.request('/api/connector', headers={'Origin':'https://other.example'})[0],403)
        body={'course':{'id':'pku_1_1','name':'测试'},'materials':[], 'collection':{'provider':'pku-blackboard','courseKey':'_1_1','checkedAt':'2026-11-11T00:00:00Z','sections':{name:{'count':0,'url':'https://course.pku.edu.cn/content?course_id=_1_1'} for name in ['notices','assignments','courseware']}}}
        headers={'Content-Type':'application/json','Origin':'chrome-extension://test','X-Keji-Key':key}
        self.assertEqual(self.request('/api/blackboard/imports',body,'POST',headers)[0],200)
        catalog=self.request('/api/catalog')[1]
        self.assertEqual(catalog['collections'][0]['sections']['notices']['count'],0)
        body['schedules']=[{'title':'上课安排','weekday':4,'startTime':'09:00','endTime':'10:50','periods':'7~8','location':'示例教室A','rawText':'星期四7~8节','source':{'url':'https://course.pku.edu.cn/info?course_id=_1_1','title':'课程基本信息','locator':'_info_1'}}]
        body['collection']['timetable']={'status':'found','count':1,'url':'https://course.pku.edu.cn/info?course_id=_1_1'}
        self.assertEqual(self.request('/api/blackboard/imports',body,'POST',headers)[0],200)
        self.assertEqual(self.request('/api/catalog')[1]['schedules'][0]['location'],'示例教室A')
        invalid=copy.deepcopy(body);invalid['schedules'][0]['source']['url']='https://course.pku.edu.cn/info?course_id=_2_1'
        self.assertEqual(self.request('/api/blackboard/imports',invalid,'POST',headers)[0],400)
        invalid=copy.deepcopy(body);invalid['collection']['timetable']['count']=0
        self.assertEqual(self.request('/api/blackboard/imports',invalid,'POST',headers)[0],400)
        self.assertEqual(len(self.request('/api/catalog')[1]['schedules']),1)


    def test_no_path_traversal_or_unknown_api(self):
        self.assertEqual(self.request('/../server/app.py')[0], 404)
        self.assertEqual(self.request('/api/missing')[0], 404)

    def test_material_file_is_saved_in_the_chosen_directory(self):
        from server.app import ROOT
        self.request('/api/imports', fixture(), 'POST')
        material = next(item for item in self.request('/api/catalog')[1]['materials'] if item['title'] == '第二次作业')
        storage = self.request('/api/materials/storage')[1]
        self.assertEqual(Path(storage['directory']).name, 'materials')
        self.assertFalse(storage['custom'])
        self.assertEqual(self.request('/api/materials/storage', {'directory': 'materials'}, 'POST')[0], 400)
        self.assertEqual(self.request('/api/materials/storage', {'directory': str(ROOT / 'server')}, 'POST')[0], 400)
        chosen = Path(self.temp.name) / 'slides'
        self.assertTrue(self.request('/api/materials/storage', {'directory': str(chosen)}, 'POST')[1]['custom'])
        payload = {'filename': '第1讲.txt', 'contentBase64': base64.b64encode('断言与测试'.encode()).decode(),
                   'sourceUrl': 'https://course.pku.edu.cn/slides/1.txt'}
        status, saved = self.request(f"/api/records/{material['id']}/files", payload, 'POST')
        self.assertEqual(status, 201)
        self.assertEqual(saved['pageCount'], 1)
        account = current_user(self.base, self.session)
        self.assertTrue(next((chosen / account / 'se' / material['id']).glob('*')).is_file())
        status, again = self.request(f"/api/records/{material['id']}/files", payload, 'POST')
        self.assertEqual((status, again['duplicate'], again['id']), (200, True, saved['id']))
        pages = self.request(f"/api/records/{material['id']}/files/{saved['id']}/pages")[1]
        self.assertEqual(pages['pages'][0]['text'], '断言与测试')
        stored = next(item for item in self.request('/api/catalog')[1]['materials'] if item['id'] == material['id'])
        self.assertIn(saved['id'], [item['id'] for item in stored['files']])
        self.assertEqual(self.request(f"/api/records/{material['id']}/files", {'filename': '../x.txt', 'contentBase64': base64.b64encode(b'a').decode()}, 'POST')[0], 400)
        self.assertEqual(self.request(f"/api/records/{material['id']}/files", {'filename': 'tool.exe', 'contentBase64': base64.b64encode(b'a').decode()}, 'POST')[0], 400)
        deadline = self.request('/api/catalog')[1]['deadlines'][0]
        self.assertEqual(self.request(f"/api/records/{deadline['id']}/files", payload, 'POST')[0], 404)
        key = self.request('/api/connector')[1]['pairingCode']
        slide = io.BytesIO()
        with zipfile.ZipFile(slide, 'w') as package:
            package.writestr('ppt/slides/slide1.xml', '''<?xml version="1.0" encoding="UTF-8"?>
<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:txBody><a:p><a:r><a:t>不变式</a:t></a:r></a:p></p:txBody></p:sld>''')
        ppt = {'filename': '第2讲.pptx', 'contentBase64': base64.b64encode(slide.getvalue()).decode()}
        denied = {'Content-Type': 'application/json', 'Origin': 'chrome-extension://test', 'X-Keji-Key': 'nope'}
        self.assertEqual(self.request(f"/api/records/{material['id']}/files", ppt, 'POST', denied)[0], 400)
        allowed = {'Content-Type': 'application/json', 'Origin': 'chrome-extension://test', 'X-Keji-Key': key}
        status, ppt_saved = self.request(f"/api/records/{material['id']}/files", ppt, 'POST', allowed)
        self.assertEqual(status, 201)
        self.assertEqual(self.request(f"/api/records/{material['id']}/files/{ppt_saved['id']}/pages")[1]['pages'][0]['text'], '不变式')
        pdf = b'%PDF-1.1\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n3 0 obj << /Type /Page /Parent 2 0 R >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF'
        pdf_body = {'filename': 'notes.pdf', 'contentBase64': base64.b64encode(pdf).decode()}
        status, pdf_saved = self.request(f"/api/records/{material['id']}/files", pdf_body, 'POST')
        self.assertEqual((status, pdf_saved['pageCount']), (201, 1))
        self.assertFalse(self.request('/api/materials/storage', {'directory': ''}, 'POST')[1]['custom'])
        self.assertEqual(self.request(f"/api/records/{material['id']}/files/{saved['id']}")[0], 404)

    def test_course_page_saves_bytes_without_a_filename_suffix(self):
        self.request('/api/imports', fixture(), 'POST')
        material = next(item for item in self.request('/api/catalog')[1]['materials'] if item['title'] == '第二次作业')
        key = self.request('/api/connector')[1]['pairingCode']
        path = f"/api/records/{material['id']}/files"
        pdf = b'%PDF-1.1\n% course-page\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n3 0 obj << /Type /Page /Parent 2 0 R >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF'
        headers = {
            'Content-Type': 'application/octet-stream', 'Origin': 'https://course.pku.edu.cn',
            'X-Keji-Key': key, 'X-Keji-Filename': quote('第1次课-软件工程课程简介'),
            'X-Keji-Type': 'application/octet-stream', 'X-Keji-Source': 'https://course.pku.edu.cn/bbcswebdav/xid-1',
        }
        denied = dict(headers, **{'X-Keji-Key': 'nope'})
        self.assertEqual(self.raw(path, pdf, denied)[0], 400)
        status, saved = self.raw(path, pdf, headers)
        self.assertEqual(status, 201)
        self.assertEqual(saved['filename'], '第1次课-软件工程课程简介.pdf')
        self.assertEqual(saved['pageCount'], 1)
        self.assertEqual(self.raw(path, pdf, headers)[0], 200)
        slide = io.BytesIO()
        with zipfile.ZipFile(slide, 'w') as package:
            package.writestr('ppt/slides/slide1.xml', '<a:t xmlns:a="urn:t">页码</a:t>')
        status, deck = self.raw(path, slide.getvalue(), dict(headers, **{'X-Keji-Filename': quote('第2次课')}))
        self.assertEqual((status, deck['filename']), (201, '第2次课.pptx'))
        self.assertEqual(self.raw(path, b'not-a-course-file', headers)[0], 400)
        video = b'\x00\x00\x00\x18ftypisom' + b'\x00' * 8
        status, skipped = self.raw(path, video, dict(headers, **{'X-Keji-Filename': quote('课堂录像'), 'X-Keji-Type': 'video/mp4'}))
        self.assertEqual(status, 400)
        self.assertIn('跳过视频', skipped['error'])
        self.assertEqual(self.raw(path, pdf, dict(headers, **{'X-Keji-Filename': quote('录像.mp4')}))[0], 400)
        options = Request(self.base + path, method='OPTIONS', headers={'Origin': 'https://course.pku.edu.cn', 'Access-Control-Request-Method': 'POST'})
        with urlopen(options) as result:
            self.assertEqual(result.status, 204)
            self.assertEqual(result.headers['Access-Control-Allow-Origin'], 'https://course.pku.edu.cn')
            self.assertEqual(result.headers['Access-Control-Allow-Private-Network'], 'true')

    def raw(self, path, data, headers):
        request = Request(self.base + path, data=data, method='POST', headers=headers)
        try:
            with urlopen(request) as result:
                return result.status, json.load(result)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

class BlackboardTests(unittest.TestCase):
    def test_snapshot_counts_and_source_course_must_match(self):
        from server.blackboard import validate_collection
        body = {'course': {'id':'pku_1_1','name':'测试课'},'materials':[], 'collection': {'provider':'pku-blackboard','courseKey':'_1_1','checkedAt':'2026-11-11T00:00:00Z','sections':{name:{'count':0,'url':'https://course.pku.edu.cn/content?course_id=_1_1'} for name in ['notices','assignments','courseware']}}}
        self.assertEqual(validate_collection(body)['sections']['notices']['count'],0)
        self.assertEqual(CourseImport.parse(body).records,[])
        body['collection']['sections']['notices']['count']=1
        with self.assertRaises(ValidationError):CourseImport.parse(body)
        body['collection']['sections']['notices']['count']=0
        body['collection']['sections']['assignments']['url']='https://course.pku.edu.cn/content?course_id=_2_1'
        with self.assertRaises(ValidationError):validate_collection(body)


class AccountIsolationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = CourseRepository(Path(self.temp.name) / 'test.sqlite3')

    def test_same_course_and_source_are_stored_once_per_account(self):
        body = fixture()
        self.assertEqual(self.repo.save_import(USER, CourseImport.parse(body))['importId'], 1)
        self.assertEqual(self.repo.save_import(OTHER, CourseImport.parse(body))['importId'], 1)
        deadline = self.repo.catalog(USER)['deadlines'][0]
        self.repo.set_done(USER, deadline['id'], True)
        mine, theirs = self.repo.catalog(USER), self.repo.catalog(OTHER)
        self.assertEqual((len(mine['courses']), len(mine['materials']), mine['deadlines'][0]['done']), (1, 1, True))
        self.assertEqual((len(theirs['courses']), len(theirs['materials']), theirs['deadlines'][0]['done']), (1, 1, False))
        changed = fixture()
        changed['materials'][0]['content'] = '更新后的要求'
        again = self.repo.save_import(USER, CourseImport.parse(changed))
        self.assertEqual((again['updated'], again['importId']), (1, 2))
        self.assertEqual(self.repo.catalog(OTHER)['materials'][0]['content'], '完成OOA分析与设计')
        material = mine['materials'][0]['id']
        self.assertEqual([v['record']['content'] for v in self.repo.history(OTHER, material)], ['完成OOA分析与设计'])
        self.assertEqual([(v['version'], v['record']['content']) for v in self.repo.history(USER, material)],
                         [(2, '更新后的要求'), (1, '完成OOA分析与设计')])

    def test_records_of_one_account_are_unknown_to_another(self):
        self.repo.save_import(USER, CourseImport.parse(fixture()))
        deadline = self.repo.catalog(USER)['deadlines'][0]
        with self.assertRaises(KeyError):
            self.repo.set_done(OTHER, deadline['id'], True)
        self.assertEqual(self.repo.history(OTHER, deadline['id']), [])
        self.assertFalse(self.repo.catalog(USER)['deadlines'][0]['done'])
        self.repo.create_course(USER, {'id': 'se', 'name': '软件工程'})
        self.repo.create_course(OTHER, {'id': 'se', 'name': '另一门同编号的课'})
        with self.assertRaises(ValidationError):
            self.repo.create_course(USER, {'id': 'se', 'name': '改名'})
        self.assertEqual([c['name'] for c in self.repo.catalog(OTHER)['courses']], ['另一门同编号的课'])


class MaterialIsolationTests(unittest.TestCase):
    """Course files and the storage directory belong to one account."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = CourseRepository(Path(self.temp.name) / 'test.sqlite3')
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), handler_for(self.repo, Path(self.temp.name)))
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)
        self.base = f'http://127.0.0.1:{self.http.server_port}'
        self.alice, self.bob = login(self.base), login(self.base, email='other@example.edu')

    def close(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join()
        self.http.RequestHandlerClass.replay_service.close()

    def call(self, path, data=None, method=None, session=None):
        request = Request(self.base + path, data=json.dumps(data).encode() if data is not None else None,
                          method=method, headers={'Content-Type': 'application/json', **(session or self.alice)})
        try:
            with urlopen(request, timeout=5) as result:
                raw = result.read()
                return result.status, json.loads(raw) if raw.lstrip()[:1] in (b'{', b'[') else raw
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_course_files_and_directory_never_cross_accounts(self):
        from server.material_files import MaterialStore
        payload = {'filename': '第1讲.txt', 'contentBase64': base64.b64encode('甲的课件'.encode()).decode()}
        self.assertEqual(self.call('/api/imports', fixture(), 'POST')[0], 200)
        self.assertEqual(self.call('/api/imports', fixture(), 'POST', self.bob)[0], 200)
        mine = self.call('/api/catalog')[1]['materials'][0]
        theirs = self.call('/api/catalog', session=self.bob)[1]['materials'][0]
        self.assertEqual(mine['id'], theirs['id'])
        self.assertEqual((mine['files'], theirs['files']), ([], []))
        status, saved = self.call(f"/api/records/{mine['id']}/files", payload, 'POST')
        self.assertEqual(status, 201)
        self.assertEqual(self.call(f"/api/records/{mine['id']}/files/{saved['id']}/pages")[1]['pages'][0]['text'], '甲的课件')
        # 乙有同编号的资料，但没有甲的文件：列表里看不到，按编号访问返回 404。
        self.assertEqual(self.call('/api/catalog', session=self.bob)[1]['materials'][0]['files'], [])
        for path in (f"/api/records/{mine['id']}/files/{saved['id']}",
                     f"/api/records/{mine['id']}/files/{saved['id']}/pages"):
            with self.subTest(path=path):
                self.assertEqual(self.call(path, session=self.bob)[0], 404)
        # 课件只能用于自己账号的回放：乙没有这份文件时，按甲的文件编号提交返回 404。
        class Summarizer:
            label = '测试模型'
            def summarize(self, replay):
                return {'chapters': [{'title': '一句', 'summary': '一句', 'cueIds': [replay['cues'][0]['id']]}]}
        self.http.RequestHandlerClass.replay_service.configure_ai(Summarizer())
        replay = {'courseId': 'se', 'title': '回放', 'filename': 'a.srt',
                  'content': '1\n00:00:00,000 --> 00:00:01,000\n一句\n'}
        rid = self.call('/api/replays', replay, 'POST', self.bob)[1]['id']
        choice = {'provider': 'ai', 'materialFile': {'recordId': mine['id'], 'fileId': saved['id']}}
        self.assertEqual(self.call(f'/api/replays/{rid}/jobs', choice, 'POST', self.bob)[0], 404)
        # 乙上传同一份文件：编号相同，各存一份。
        status, his = self.call(f"/api/records/{mine['id']}/files", payload, 'POST', self.bob)
        self.assertEqual((status, his['id']), (201, saved['id']))
        self.assertEqual(len(self.call('/api/catalog')[1]['materials'][0]['files']), 1)
        self.assertEqual(len(self.call('/api/catalog', session=self.bob)[1]['materials'][0]['files']), 1)
        self.assertEqual(self.call(f'/api/replays/{rid}/jobs', choice, 'POST', self.bob)[0], 202)
        alice, bob = current_user(self.base, self.alice), current_user(self.base, self.bob)
        store = MaterialStore(self.repo.path, ROOT)
        self.assertEqual([relative.split('/')[0] for _root, relative in store.paths_of(alice)], [alice])
        self.assertEqual([relative.split('/')[0] for _root, relative in store.paths_of(bob)], [bob])
        self.assertTrue(all((root / relative).is_file() for root, relative in store.paths_of(alice) + store.paths_of(bob)))
        # 资料目录各设各的。
        chosen = Path(self.temp.name) / 'mine'
        self.assertTrue(self.call('/api/materials/storage', {'directory': str(chosen)}, 'POST')[1]['custom'])
        self.assertEqual(Path(self.call('/api/materials/storage')[1]['directory']), chosen.resolve())
        self.assertFalse(self.call('/api/materials/storage', session=self.bob)[1]['custom'])


class RecordingCatalogTests(unittest.TestCase):
    def setUp(self):
        from server.replays import ReplayRepository
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = CourseRepository(Path(folder.name) / 'catalog.sqlite')
        self.replays = ReplayRepository(self.repo)
        self.lesson = dict(title='第三讲', time='2026-10-10 13:00:00')
        self.snapshot = dict(provider='pku-blackboard', courseKey='_1_1', checkedAt='2026-10-11T12:00:00Z',
                             sections={k: dict(count=0, url='https://course.pku.edu.cn/content?course_id=_1_1')
                                       for k in ('notices', 'assignments', 'courseware')})
        self.body = dict(course=dict(id='pku_1_1', name='合成课'), collection=self.snapshot)

    def sync(self):
        self.repo.save_import(USER, CourseImport.parse(self.body))
        return self.repo.catalog(USER)['collections'][0]

    def test_partial_scan_keeps_previous_and_resync_preserves_replay(self):
        self.snapshot['recordings'] = [self.lesson]
        item = self.sync()['recordings'][0]
        self.repo.save_import(OTHER, CourseImport.parse(self.body))
        self.assertNotEqual(item['id'], self.repo.catalog(OTHER)['collections'][0]['recordings'][0]['id'])
        self.assertEqual(self.sync()['recordings'], [item])
        self.assertEqual(self.replays.list(USER), [])
        self.assertEqual(self.repo.catalog('other-account')['collections'], [])
        del self.snapshot['recordings']
        self.assertTrue(self.sync()['recordingsStale'])
        self.assertEqual(self.sync()['recordings'], [item])
        payload = dict(courseId='pku_1_1', recordingId=item['id'], filename='lesson.srt', title='other',
                       content='1\n00:00:01,000 --> 00:00:02,000\n合成示例')
        self.repo.create_course(OTHER, self.body['course'])
        with self.assertRaises(ValidationError):
            self.replays.import_replay(OTHER, payload)
        with self.assertRaises(ValidationError):
            self.replays.import_replay(USER, dict(payload, recordingId='missing'))
        self.assertFalse(self.replays.import_replay(USER, payload)['duplicate'])
        self.assertTrue(self.replays.import_replay(USER, dict(payload, content=payload['content']+'新'))['duplicate'])
        self.snapshot['recordings'] = []
        self.assertEqual(self.sync()['recordings'], [])
        self.assertEqual(self.replays.list(USER)[0]['title'], self.lesson['title'])
        self.assertEqual(self.replays.list(USER)[0]['recordingId'], item['id'])
        self.assertEqual(self.replays.list(OTHER), [])

    def test_invalid_rows_cannot_replace_catalog(self):
        for rows in [None, [self.lesson]*2, [dict(self.lesson, time='2026-02-30 12:00:00')],
                     [dict(self.lesson, href='private')], [dict(self.lesson, title='token=private')]]:
            self.snapshot['recordings'] = rows
            with self.assertRaises(ValidationError):
                self.sync()
        self.assertEqual(self.repo.catalog(USER)['courses'], [])
