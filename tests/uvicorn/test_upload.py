import json
import re

import httpx
import pytest
from genro_tytx import to_tytx
from rpc_checks import server_message

from gramlot.server.upload import UPLOAD_BLOCK_SIZE

from gramlot_py_server.uvicorn import Application
from lifespan_transport import LifespanTransport

PAGE = '''from gramlot import Page as BasePage, upload
from gramlot.server import UploadTarget
class Sink(UploadTarget):
    def __init__(self, fields, context):
        self.fields = fields
        self.context = context
        super().__init__(max_bytes=10)
        self.data = bytearray()
    def write(self, chunk): self.data.extend(chunk)
    def finish(self): return {"state": "completed", "result": {"content": self.data.decode(), "fields": self.fields, "context": self.context}}
    def abort(self): return {"state": "unsaved"}
    def status(self): return {"state": "pending"}
class Page(BasePage):
    def main(self, root): root.div('Upload')
    @upload
    def import_source(self, metadata): return Sink(metadata["fields"], metadata["context"])
'''


@pytest.mark.asyncio
async def test_stream_upload_and_reconcile_with_ownership_and_single_use(tmp_path):
    (tmp_path / 'index.py').write_text(PAGE)
    app = Application(tmp_path, mount_path='/py')
    transport = LifespanTransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
        response = await client.get('/py/')
        match = re.search(r'await new PageBootstrap\((.+)\)\.run\(\);</script>', response.text)
        config = json.loads(match.group(1))['config']
        assert config['uploadUrl'] == '/py/gramlot/upload'
        assert 'upload' in config['capabilities']
        async def rpc(name, params):
            request = {'id':'id', 'pageId':config['pageId'], 'contentType':'upload', 'name':name, 'params':params}
            response = await client.post('/py/gramlot/rpc', content=to_tytx(request), headers={'content-type':'application/json'})
            return server_message(response.text)
        result = await rpc('prepare', {'operation':'import_source', 'metadata':{'name':'a.txt','size':2,'mediaType':'text/plain','context':{'recordId':'saved-123'},'fields':{'title':'Example','nested':{'rank':2}}}})
        grant = result['value']
        headers = {'content-type':'application/octet-stream', 'x-gramlot-page-id':config['pageId'],
                   'x-gramlot-transfer-id':grant['transferId'], 'x-gramlot-upload-token':grant['authorization'], 'x-gramlot-upload-offset':'0'}
        async with httpx.AsyncClient(transport=transport, base_url='http://test') as other:
            assert (await other.post(config['uploadUrl'], headers=headers, content=b'ok')).status_code == 403
        response = await client.post(config['uploadUrl'], headers=headers, content=b'ok')
        assert response.status_code == 200
        assert server_message(response.text) == {'state':'completed', 'result':{'content':'ok', 'context':{'recordId':'saved-123'}, 'fields':{'title':'Example','nested':{'rank':2}}}}
        assert (await client.post(config['uploadUrl'], headers=headers, content=b'ok')).status_code == 403
        assert (await rpc('status', {'transferId':grant['transferId']}))['value'] == {'state':'completed', 'result':{'content':'ok', 'context':{'recordId':'saved-123'}, 'fields':{'title':'Example','nested':{'rank':2}}}}


@pytest.mark.asyncio
async def test_upload_over_declared_size_fails_and_cleans_partial(tmp_path):
    (tmp_path / 'index.py').write_text(PAGE)
    app = Application(tmp_path)
    transport = LifespanTransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
        document = await client.get('/')
        match = re.search(r'await new PageBootstrap\((.+)\)\.run\(\);</script>', document.text)
        config = json.loads(match.group(1))['config']
        async def rpc(name, params):
            req = {'id':'id', 'pageId':config['pageId'], 'contentType':'upload', 'name':name, 'params':params}
            response = await client.post('/gramlot/rpc', content=to_tytx(req), headers={'content-type':'application/json'})
            return server_message(response.text)
        grant = (await rpc('prepare', {'operation':'import_source', 'metadata':{'name':'a','size':2,'mediaType':'text/plain','context':{},'fields':{}}}))['value']
        headers = {'content-type':'application/octet-stream', 'x-gramlot-page-id':config['pageId'],
                   'x-gramlot-transfer-id':grant['transferId'], 'x-gramlot-upload-token':grant['authorization'], 'x-gramlot-upload-offset':'0'}
        assert (await client.post('/gramlot/upload', headers=headers, content=b'oversize')).status_code == 400
        assert (await rpc('status', {'transferId':grant['transferId']}))['value'] == {'state':'unsaved'}


@pytest.mark.asyncio
async def test_trusted_identity_provider_is_called_for_control_and_binary_requests(tmp_path):
    (tmp_path / 'index.py').write_text('''from gramlot import Page as BasePage, endpoint, upload
from gramlot.server import UploadTarget
class Sink(UploadTarget):
    def __init__(self, identity):
        super().__init__(max_bytes=1)
        self.identity = identity
    def write(self, chunk): pass
    def finish(self): return {"state":"completed", "result":self.identity}
    def abort(self): return {"state":"unsaved"}
    def status(self): return {"state":"pending"}
class Page(BasePage):
    def main(self, root): root.div('Upload')
    @endpoint
    def who(self, identity): return {"trusted":self.request_identity, "client":identity}
    @upload
    def receive(self, metadata): return Sink(self.request_identity)
''')
    paths = []
    async def identity_provider(scope):
        paths.append(scope['path'])
        return scope['authenticated_identity']
    app = Application(tmp_path, identity_provider=identity_provider)
    async def trusted_middleware(scope, receive, send):
        if scope['type'] == 'http':
            scope = {**scope, 'authenticated_identity': 'alice'}
        await app(scope, receive, send)
    transport = LifespanTransport(app=trusted_middleware)
    async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
        document = await client.get('/')
        config = json.loads(re.search(r'await new PageBootstrap\((.+)\)\.run\(\);</script>', document.text).group(1))['config']
        async def call(kind, name, params):
            request = {'id':'id', 'pageId':config['pageId'], 'contentType':kind, 'name':name, 'params':params}
            response = await client.post('/gramlot/rpc', content=to_tytx(request), headers={'content-type':'application/json'})
            return server_message(response.text)
        result = await call('data', 'who', {'identity':'forged'})
        assert result['value'] == {'trusted':'alice', 'client':'forged'}
        grant = (await call('upload', 'prepare', {'operation':'receive', 'metadata':{'name':'x','size':0,'mediaType':'','context':{},'fields':{}}}))['value']
        headers = {'content-type':'application/octet-stream', 'x-gramlot-page-id':config['pageId'],
                   'x-gramlot-transfer-id':grant['transferId'], 'x-gramlot-upload-token':grant['authorization'], 'x-gramlot-upload-offset':'0'}
        response = await client.post('/gramlot/upload', headers=headers, content=b'')
        assert server_message(response.text) == {'state':'completed', 'result':'alice'}
        assert paths == ['/gramlot/rpc', '/gramlot/rpc', '/gramlot/upload']


@pytest.mark.asyncio
async def test_host_rechecks_current_identity_against_operation_rule_on_binary_admission(tmp_path):
    (tmp_path / 'index.py').write_text(PAGE.replace('@upload\n', '@upload(auth="editor")\n'))
    principal = {'identity': 'alice'}
    app = Application(tmp_path, identity_provider=lambda scope: principal['identity'])
    app.gramlot_server.evaluate_auth = lambda rule, *, owner, identity: None if rule is None or identity == 'alice' else 'not_authorized'
    transport = LifespanTransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
        document = await client.get('/')
        config = json.loads(re.search(r'await new PageBootstrap\((.+)\)\.run\(\);</script>', document.text).group(1))['config']
        request = {'id':'id', 'pageId':config['pageId'], 'contentType':'upload', 'name':'prepare',
                   'params':{'operation':'import_source', 'metadata':{'name':'x','size':2,'mediaType':'','context':{},'fields':{}}}}
        grant = server_message((await client.post('/gramlot/rpc', content=to_tytx(request), headers={'content-type':'application/json'})).text)['value']
        headers = {'content-type':'application/octet-stream', 'x-gramlot-page-id':config['pageId'],
                   'x-gramlot-transfer-id':grant['transferId'], 'x-gramlot-upload-token':grant['authorization'], 'x-gramlot-upload-offset':'0'}
        principal['identity'] = 'bob'
        assert (await client.post('/gramlot/upload', headers=headers, content=b'ok')).status_code == 403
        principal['identity'] = 'alice'
        assert (await client.post('/gramlot/upload', headers=headers, content=b'ok')).status_code == 200


@pytest.mark.asyncio
async def test_close_cleans_prepared_upload_after_checking_owner(tmp_path):
    (tmp_path / 'index.py').write_text(PAGE)
    app = Application(tmp_path)
    transport = LifespanTransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
        document = await client.get('/')
        config = json.loads(re.search(r'await new PageBootstrap\((.+)\)\.run\(\);</script>', document.text).group(1))['config']
        request = {'id':'id', 'pageId':config['pageId'], 'contentType':'upload', 'name':'prepare',
                   'params':{'operation':'import_source', 'metadata':{'name':'x','size':0,'mediaType':'','context':{},'fields':{}}}}
        grant = server_message((await client.post('/gramlot/rpc', content=to_tytx(request), headers={'content-type':'application/json'})).text)['value']
        record = app.gramlot_server._uploads._records[grant['transferId']]
        async with httpx.AsyncClient(transport=transport, base_url='http://test') as other:
            await other.post('/gramlot/close', json={'pageId':config['pageId']})
            assert grant['transferId'] in app.gramlot_server._uploads._records
        await client.post('/gramlot/close', json={'pageId':config['pageId']})
        assert await record['transfer'].status() == {'state':'unsaved'}
        assert grant['transferId'] not in app.gramlot_server._uploads._records


@pytest.mark.asyncio
async def test_upload_in_two_blocks_answers_pending_then_completed(tmp_path):
    # Each POST carries one block of UPLOAD_BLOCK_SIZE bytes; the last block may be shorter.
    (tmp_path / 'index.py').write_text(PAGE.replace('max_bytes=10', 'max_bytes=1048576')
                                       .replace('"content": self.data.decode()', '"content": len(self.data)'))
    app = Application(tmp_path)
    transport = LifespanTransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
        document = await client.get('/')
        config = json.loads(re.search(r'await new PageBootstrap\((.+)\)\.run\(\);</script>', document.text).group(1))['config']
        size = UPLOAD_BLOCK_SIZE + 10
        request = {'id':'id', 'pageId':config['pageId'], 'contentType':'upload', 'name':'prepare',
                   'params':{'operation':'import_source', 'metadata':{'name':'x','size':size,'mediaType':'','context':{},'fields':{}}}}
        grant = server_message((await client.post('/gramlot/rpc', content=to_tytx(request), headers={'content-type':'application/json'})).text)['value']
        headers = {'content-type':'application/octet-stream', 'x-gramlot-page-id':config['pageId'],
                   'x-gramlot-transfer-id':grant['transferId'], 'x-gramlot-upload-token':grant['authorization']}
        first = await client.post('/gramlot/upload', headers={**headers, 'x-gramlot-upload-offset':'0'},
                                  content=b'a' * UPLOAD_BLOCK_SIZE)
        assert first.status_code == 200
        assert server_message(first.text) == {'state':'pending', 'offset':UPLOAD_BLOCK_SIZE}
        second = await client.post('/gramlot/upload', headers={**headers, 'x-gramlot-upload-offset':str(UPLOAD_BLOCK_SIZE)},
                                   content=b'b' * 10)
        assert second.status_code == 200
        assert server_message(second.text) == {'state':'completed', 'result':{'content':size, 'context':{}, 'fields':{}}}


CHAT_PAGE = '''from gramlot import Page as BasePage, ChatPageStore
class Page(BasePage):
    def main(self, root): root.div('Chat')
class PageStore(ChatPageStore):
    pass
'''


@pytest.mark.asyncio
async def test_attachment_route_serves_committed_chat_images_only_to_the_page_owner(tmp_path):
    (tmp_path / 'index.py').write_text(CHAT_PAGE)
    app = Application(tmp_path, mount_path='/site')
    transport = LifespanTransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
        html = (await client.get('/site/')).text
        config = json.loads(re.search(r'await new PageBootstrap\((.+)\)\.run\(\);</script>', html)[1])['config']
        page_id = config['pageId']

        async def control(name, params):
            request = dict(id='r', pageId=page_id, contentType='upload', name=name, params=params)
            reply = await client.post(config['rpcUrl'], headers={'content-type':'application/json'}, content=to_tytx(request))
            return server_message(reply.text)['value']

        async def attach(name, media, payload):
            grant = await control('prepare', dict(operation='chat_files.receive', metadata={
                'name':name, 'mediaType':media, 'size':len(payload), 'fields':{}, 'context':{}}))
            headers = {'content-type':'application/octet-stream', 'x-gramlot-page-id':page_id,
                       'x-gramlot-transfer-id':grant['transferId'], 'x-gramlot-upload-token':grant['authorization']}
            for offset in range(0, len(payload), UPLOAD_BLOCK_SIZE):
                reply = await client.post(config['uploadUrl'], content=payload[offset:offset + UPLOAD_BLOCK_SIZE],
                                          headers=headers | {'x-gramlot-upload-offset':str(offset)})
                assert reply.status_code == 200
            return server_message(reply.text)['result']

        payload = b'\x89PNG\r\n\x1a\n' + bytes(3 * UPLOAD_BLOCK_SIZE)
        image = await attach('large.png', 'image/png', payload)
        url = image['url']
        assert url == f"/site/gramlot/attachment/{page_id}/{image['ref']}"
        reply = await client.get(url)
        assert reply.status_code == 200 and reply.content == payload
        assert reply.headers['content-type'] == 'image/png'
        assert reply.headers['cache-control'] == 'private, no-store'
        assert reply.headers['x-content-type-options'] == 'nosniff'
        assert reply.headers['content-security-policy'] == "default-src 'none'; sandbox"
        reply = await client.post(url)
        assert reply.status_code == 405 and reply.headers['allow'] == 'GET'

        text = await attach('notes.txt', 'text/plain', b'plain text')
        base = f'/site/gramlot/attachment/{page_id}/'
        for path in (base + text['ref'], base + 'unknown', base + image['ref'] + '/extra',
                     f"/site/gramlot/attachment/unknown/{image['ref']}"):
            assert (await client.get(path)).status_code == 404
        async with httpx.AsyncClient(transport=transport, base_url='http://test') as guest:
            assert (await guest.get(url)).status_code == 404
        await client.post(config['closeUrl'], json={'pageId':page_id})
        assert (await client.get(url)).status_code == 404


@pytest.mark.asyncio
async def test_attachment_route_answers_404_for_a_page_without_chat_store(tmp_path):
    (tmp_path / 'index.py').write_text(PAGE)
    app = Application(tmp_path, websocket=True)
    transport = LifespanTransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
        html = (await client.get('/')).text
        page_id = json.loads(re.search(r'await new PageBootstrap\((.+)\)\.run\(\);</script>', html)[1])['config']['pageId']
        assert (await client.get(f'/gramlot/attachment/{page_id}/ref')).status_code == 404
