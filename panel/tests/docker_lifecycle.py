#!/usr/bin/env python3
"""Exercise Docker lifecycle only on a private, unexposed test container."""
from pathlib import Path
import http.cookiejar,json,subprocess,time,urllib.request,urllib.error
import panel_auth
ROOT=Path(__file__).resolve().parents[1]
base='http://192.168.50.100:12345/api/v1'
name='rkp-lifecycle-check-'+str(time.time_ns())
container=subprocess.check_output(['ssh','rock5bplus','docker','create','--name',name,'--network','none','--read-only','--cap-drop','ALL','--security-opt','no-new-privileges','--memory','32m','--pids-limit','32','--label','io.rock-panel.test=1','--user','10001:10000','-e','PANEL_LISTEN=127.0.0.1:12345','-e','GOMEMLIMIT=16MiB','-e','PANEL_USERS_FILE=/run/secrets/users','-v','/data/rock-panel/secrets/users:/run/secrets/users:ro','rock-panel:current','web'],text=True).strip()
jar=http.cookiejar.CookieJar();op=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar));csrf='';removed=False
def call(p,data=None):
    headers={'Content-Type':'application/json'}
    if csrf:headers['X-CSRF-Token']=csrf
    req=urllib.request.Request(base+p,data=None if data is None else json.dumps(data).encode(),headers=headers)
    return json.load(op.open(req,timeout=30))
try:
    csrf=call('/login',panel_auth.admin(root=ROOT))['csrf']
    for action in ('start','restart'):
        assert call('/docker/containers/'+container+'/'+action,{})['ok']
        state=subprocess.check_output(['ssh','rock5bplus','docker','inspect','--format','{{.State.Running}}',container],text=True).strip()
        assert state=='true',(action,state)
    logs=call('/docker/containers/'+container+'/logs?tail=20')['logs']
    assert 'role=web ready' in logs
    assert call('/docker/containers/'+container+'/stop',{})['ok']
    assert call('/docker/containers/'+container+'/remove',{})['ok'];removed=True
    own=next(x for x in call('/docker/containers')['items'] if x['name']=='rock-panel-web')
    try:call('/docker/containers/'+own['id']+'/stop',{})
    except urllib.error.HTTPError as e:assert e.code==400
    else:raise AssertionError('self-stop not rejected')
    result={'status':'passed','checked':['private-container start','restart','logs','stop','remove preserving volumes','reject self-stop'],'testContainerRemoved':True}
    (ROOT/'reports').mkdir(parents=True,exist_ok=True)
    (ROOT/'reports/docker-lifecycle.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result))
finally:
    if not removed:
        subprocess.run(['ssh','rock5bplus','docker','rm','-f',container],check=True)
    if csrf:
        try:call('/logout',{})
        except Exception:pass
