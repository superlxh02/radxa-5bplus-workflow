#!/usr/bin/env python3
"""Real LAN smoke test; creates and removes only its unique test directory."""
from pathlib import Path
import hashlib,io,json,time,urllib.request,urllib.parse,http.cookiejar,zipfile,tarfile

BASE='http://192.168.50.100:12345'
ROOT=Path(__file__).resolve().parents[1]
jar=http.cookiejar.CookieJar()
op=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
csrf=''
def request(path,data=None,method=None,headers=None,raw=False):
    hdr=dict(headers or {})
    if data is not None and not isinstance(data,bytes):
        data=json.dumps(data).encode();hdr['Content-Type']='application/json'
    method=method or ('POST' if data is not None else 'GET')
    if method not in ('GET','HEAD') and csrf:hdr['X-CSRF-Token']=csrf
    req=urllib.request.Request(BASE+'/api/v1'+path,data=data,method=method,headers=hdr)
    with op.open(req,timeout=60) as res:
        body=res.read()
        return body if raw else json.loads(body)
session=request('/login',{'password':(ROOT/'.secrets/password').read_text().strip()})
csrf=session['csrf']
folder='/home/dev-lxh/.rock-panel-smoke-'+str(time.time_ns())
cleanup=False
try:
    assert request('/snapshot')['cpu']['model']=='Rockchip RK3588'
    processes=request('/processes?limit=10')
    assert processes['items']
    pid=processes['items'][0]['pid']
    assert request('/processes/'+str(pid)+'/threads')['sharedMemory']
    assert request('/proxy')['available']
    assert request('/thermal/control')['startThreshold']==50
    assert request('/docker/containers')['available']
    request('/files/mkdir',{'path':folder});cleanup=True
    request('/files/mkdir',{'path':folder+'/empty'})
    payload=(b'ROCK-PANEL streaming test \x00\xff\n'*81920)[:2*1024*1024]
    name=folder+"/中文 空格 ' quote.bin"
    task=request('/files/upload/init',{'path':name,'size':len(payload),'policy':'ask'})
    for offset in range(0,len(payload),1024*1024):
        chunk=payload[offset:offset+1024*1024]
        result=request('/files/upload/'+task['id']+'?offset='+str(offset),chunk,method='PUT',headers={'Content-Type':'application/octet-stream'})
        assert result['offset']==offset+len(chunk)
    request('/files/upload/'+task['id']+'/commit',{})
    q=urllib.parse.urlencode({'path':name})
    downloaded=request('/files/download?'+q,raw=True)
    assert hashlib.sha256(downloaded).digest()==hashlib.sha256(payload).digest()
    partial=request('/files/download?'+q,headers={'Range':'bytes=10-99'},raw=True)
    assert partial==payload[10:100]
    request('/files/chmod',{'path':name,'mode':'0640'})
    assert request('/files/stat?'+q)['mode'].endswith('rw-r-----')
    copy=folder+'/copy.bin'
    request('/files/copy',{'path':name,'target':copy})
    renamed=folder+'/renamed.bin'
    request('/files/rename',{'path':copy,'target':renamed})
    listing=request('/files/list?'+urllib.parse.urlencode({'path':folder,'hidden':'1'}))
    assert len(listing['items'])==3
    for fmt in ('zip','tar'):
        archive=request('/files/archive?'+urllib.parse.urlencode({'paths':json.dumps([folder]),'format':fmt}),raw=True)
        if fmt=='zip':
            z=zipfile.ZipFile(io.BytesIO(archive));assert z.testzip() is None
            entries=z.namelist();assert any(x.endswith('/empty/') for x in entries)
            actual=next(z.read(x) for x in entries if x.endswith("中文 空格 ' quote.bin"))
        else:
            z=tarfile.open(fileobj=io.BytesIO(archive));entries=z.getnames()
            actual=next(z.extractfile(x).read() for x in z.getmembers() if x.name.endswith("中文 空格 ' quote.bin"))
        assert actual==payload
    request('/files/remove',{'paths':[renamed],'recursive':False})
    result={'status':'passed','endpoint':BASE,'checked':['login+csrf','real host snapshot','processes+threads','Docker status','Mihomo status','thermal status','SFTP mkdir/list/stat/chmod/copy/rename/remove','2MiB chunk upload+commit','SHA256 download','HTTP Range','ZIP/TAR+empty-directory'],'payloadBytes':len(payload),'testPath':folder,'time':time.strftime('%Y-%m-%d %H:%M:%S')}
    (ROOT/'reports').mkdir(parents=True,exist_ok=True)
    (ROOT/'reports/smoke.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print(json.dumps(result,ensure_ascii=False))
finally:
    if cleanup:
        request('/files/remove',{'paths':[folder],'recursive':True})
    request('/logout',{})
