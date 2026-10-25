#!/usr/bin/env python3
"""Exercise inactive profile CRUD/update with a private loopback fixture; keep active vendor."""
from pathlib import Path
import http.cookiejar,json,subprocess,time,urllib.request,urllib.parse
ROOT=Path(__file__).resolve().parents[1]
BASE='http://192.168.50.100:12345/api/v1'
SOURCE='''proxies:
  - name: rkp-fixture-node
    type: ss
    server: 127.0.0.1
    port: 9
    cipher: aes-128-gcm
    password: fixture-only-not-a-real-credential
proxy-groups:
  - name: PROXY
    type: select
    proxies: [rkp-fixture-node]
rules: ["MATCH,DIRECT"]
'''
REMOTE='''import http.server,json,os,time
source=%r
stop=False
class Handler(http.server.BaseHTTPRequestHandler):
 def do_GET(self):
  global stop
  if self.path=='/stop':stop=True;body=b'stopped'
  else:body=source.encode()
  self.send_response(200);self.send_header('Content-Type','application/yaml');self.send_header('subscription-userinfo','upload=10; download=20; total=1024; expire=2000000000');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
 def log_message(self,*args):pass
server=http.server.HTTPServer(('127.0.0.1',0),Handler);server.timeout=1
print(json.dumps({'port':server.server_port,'pid':os.getpid()}),flush=True)
end=time.monotonic()+150
while not stop and time.monotonic()<end:server.handle_request()
server.server_close()
'''%SOURCE
jar=http.cookiejar.CookieJar();op=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar));csrf='';process=None;port=None;created=[];report=None

def call(path,data=None,method=None):
 headers={'Content-Type':'application/json','X-CSRF-Token':csrf}
 req=urllib.request.Request(BASE+path,data=None if data is None else json.dumps(data).encode(),method=method,headers=headers)
 with op.open(req,timeout=180) as res:return json.load(res)
try:
 csrf=call('/login',{'password':(ROOT/'.secrets/password').read_text().strip()})['csrf']
 before=call('/proxy/profiles');active=before['activeId']
 assert active and before['items']
 initial_ids={i['id'] for i in before['items']}
 assert not any(key in json.dumps(before) for key in ('subscription?','source.yaml','fixture-only'))
 nodes=call('/proxy/nodes');assert nodes['items'];selected=nodes['selected']
 first=call('/proxy/profiles/import',{'name':'rkp-file-test-'+str(time.time_ns()),'source':SOURCE})
 file_id=next(i['id'] for i in first['items'] if i['id'] not in initial_ids);created.append(file_id)
 assert first['activeId']==active
 renamed=call('/proxy/profiles/'+file_id+'/rename',{'name':'rkp-renamed-test'})
 assert next(i for i in renamed['items'] if i['id']==file_id)['name']=='rkp-renamed-test'
 process=subprocess.Popen(['ssh','-T','rock5bplus','python3','-u','-'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
 process.stdin.write(REMOTE);process.stdin.close();info=json.loads(process.stdout.readline());port=info['port']
 direct='http://127.0.0.1:'+str(port)+'/sub?fixture=non-secret'
 link='clash://install-config?'+urllib.parse.urlencode({'url':direct,'name':'fixture'})
 result=call('/proxy/profiles/import',{'name':'rkp-url-test-'+str(time.time_ns()),'url':link})
 url_id=next(i['id'] for i in result['items'] if i['id'] not in initial_ids|set(created));created.append(url_id)
 meta=next(i for i in result['items'] if i['id']==url_id)
 assert meta['kind']=='url' and meta['usage']['total']==1024 and meta['sourceHost']=='127.0.0.1'
 assert 'fixture=non-secret' not in json.dumps(result) and 'url' not in meta and 'source' not in meta
 updated=call('/proxy/profiles/'+url_id+'/update',{})
 assert updated['activeId']==active
 after_nodes=call('/proxy/nodes');assert after_nodes['selected']==selected
 report={'status':'passed','checked':['existing active profile migration','inactive YAML import','rename','Clash install-config URL import from loopback fixture','subscription usage header','inactive URL refresh','URL/source not exposed','active vendor and selected node preserved'],'activeProfilePreserved':True,'nodeCount':len(nodes['items'])}
finally:
 if csrf:
  for identity in reversed(created):
   call('/proxy/profiles/'+identity,method='DELETE')
  if created:assert {i['id'] for i in call('/proxy/profiles')['items']}==initial_ids
 if process is not None:
  if port:
   subprocess.run(['ssh','rock5bplus','python3','-'],input="import urllib.request;urllib.request.urlopen('http://127.0.0.1:"+str(port)+"/stop',timeout=5).read()\n",text=True,check=True,stdout=subprocess.DEVNULL)
  try:process.wait(timeout=10)
  except subprocess.TimeoutExpired:process.terminate();process.wait(timeout=5)
  if process.stdout:process.stdout.close()
  if process.stderr:process.stderr.close()
 if csrf:call('/logout',{})
if report:
 report['testProfilesRemoved']=True;report['fixtureServerStopped']=True
 (ROOT/'reports').mkdir(parents=True,exist_ok=True)
 (ROOT/'reports/profiles-live.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
 print(json.dumps(report,ensure_ascii=False))
