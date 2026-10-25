#!/usr/bin/python3
"""Root-owned board-side manager. Requests arrive only through SSH/sudo stdin.

Never return configuration bodies, subscription URLs, controller secrets or logs.
"""
import copy
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import yaml

ROOT = Path('/data/mihomo')
USER = 'dev-lxh'
SERVICE = 'rk5b-mihomo.service'
API = 'http://127.0.0.1:9090'
LIMIT = 8 * 1024 * 1024
NO_PROXY = 'localhost,127.0.0.1,::1,192.168.50.0/24,192.168.50.100,192.168.50.1,.local'
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def command(args, check=True, **kw):
    return subprocess.run(args, check=check, capture_output=True, text=True, timeout=60, **kw)


def atomic(path, data, mode=0o600):
    if not isinstance(data, bytes):
        data = data.encode()
    fd, tmp = tempfile.mkstemp(prefix='.write-', dir=path.parent)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, 'wb') as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def load_state():
    file = ROOT / 'state.json'
    if file.exists():
        return json.loads(file.read_text())
    return dict(lan=False, system_proxy=False, tun=False, mode='rule',
                secret=secrets.token_hex(32), selections={}, subscription=None)


def save_state(state):
    atomic(ROOT / 'state.json', json.dumps(state, ensure_ascii=False, indent=2))


def active():
    return command(['systemctl', 'is-active', SERVICE], check=False).returncode == 0


def api(state, endpoint, method='GET', data=None, timeout=12):
    raw = None if data is None else json.dumps(data).encode()
    req = urllib.request.Request(API + endpoint, data=raw, method=method,
        headers={'Authorization': 'Bearer ' + state['secret'], 'Content-Type': 'application/json'})
    try:
        with OPENER.open(req, timeout=timeout) as response:
            body = response.read(LIMIT)
        return json.loads(body) if body else {}
    except Exception:
        raise RuntimeError('Mihomo 控制接口请求失败；检查服务状态或节点连通性') from None


def source_config(text):
    config = yaml.safe_load(text)
    if not isinstance(config, dict):
        raise ValueError('配置必须是 YAML 对象')
    if not config.get('proxies') and not config.get('proxy-providers'):
        raise ValueError('配置没有 proxies 或 proxy-providers')
    return config


def render(source, state):
    config = copy.deepcopy(source_config(source))
    for key in ['external-controller-unix', 'external-controller-pipe',
                'external-controller-tls', 'external-ui', 'external-ui-url',
                'external-controller-cors', 'interface-name', 'routing-mark',
                'listeners', 'inbounds', 'tunnels', 'authentication']:
        config.pop(key, None)
    config.update({'mixed-port': 7890, 'port': 0, 'socks-port': 0,
        'redir-port': 0, 'tproxy-port': 0, 'allow-lan': state['lan'],
        'bind-address': '0.0.0.0' if state['lan'] else '127.0.0.1',
        'lan-allowed-ips': ['127.0.0.0/8', '192.168.50.0/24'],
        'external-controller': '127.0.0.1:9090', 'secret': state['secret'],
        'mode': state['mode'], 'log-level': 'warning',
        'profile': {'store-selected': True, 'store-fake-ip': True}})
    # A Mac's utun/interface selection and strict routing must not follow the config.
    config['tun'] = {'enable': state['tun'], 'device': 'rk5b-tun', 'stack': 'system',
        'auto-route': True, 'auto-redirect': False, 'auto-detect-interface': True,
        'strict-route': False, 'mtu': 1500,
        'route-exclude-address': ['10.0.0.0/8', '172.16.0.0/12',
            '192.168.0.0/16', '127.0.0.0/8', '169.254.0.0/16',
            '224.0.0.0/4', '::1/128', 'fc00::/7', 'fe80::/10', 'ff00::/8'],
        'dns-hijack': ['any:53', 'tcp://any:53']}
    if state['tun']:
        dns = config.setdefault('dns', {})
        dns.update({'enable': True, 'listen': '127.0.0.1:1053',
                    'enhanced-mode': 'redir-host'})
        dns.setdefault('nameserver', ['https://dns.alidns.com/dns-query'])
    elif isinstance(config.get('dns'), dict) and 'listen' in config['dns']:
        config['dns']['listen'] = '127.0.0.1:1053'
    # User source is stored unchanged. Fixed port 7890 makes local system settings stable.
    return yaml.safe_dump(config, allow_unicode=True, sort_keys=False)


def validate(text):
    path = ROOT / '.candidate.yaml'
    atomic(path, text)
    try:
        result = command(['/usr/local/bin/mihomo', '-t', '-d', str(ROOT), '-f', str(path)], check=False)
        if result.returncode:
            raise ValueError('Mihomo 配置校验失败；旧配置保留。检查 YAML、provider 路径与 GEO 文件')
    finally:
        path.unlink(missing_ok=True)


def wait_api(state):
    for _ in range(30):
        try:
            api(state, '/version', timeout=1)
            return
        except RuntimeError:
            time.sleep(.3)
    raise RuntimeError('Mihomo 启动后未就绪')


def apply_selections(state):
    proxies = api(state, '/proxies')['proxies']
    for group, node in state.get('selections', {}).items():
        obj = proxies.get(group, {})
        if obj.get('type') == 'Selector' and node in obj.get('all', []):
            api(state, '/proxies/' + urllib.parse.quote(group, safe=''), 'PUT', {'name': node})


def apply_config(state, source=None):
    source = source if source is not None else (ROOT / 'source.yaml').read_text()
    text = render(source, state)
    validate(text)
    old_state = (ROOT / 'state.json').read_bytes() if (ROOT / 'state.json').exists() else None
    old_config = (ROOT / 'config.yaml').read_bytes() if (ROOT / 'config.yaml').exists() else None
    old_source = (ROOT / 'source.yaml').read_bytes() if (ROOT / 'source.yaml').exists() else None
    was_active = active()
    backup = ROOT / 'backups' / (time.strftime('%Y%m%d-%H%M%S') + '-' + str(time.time_ns()))
    if old_config:
        backup.mkdir(parents=True, exist_ok=True, mode=0o700)
        for name, data in [('config.yaml', old_config), ('source.yaml', old_source), ('state.json', old_state)]:
            if data is not None:
                atomic(backup / name, data)
    try:
        atomic(ROOT / 'config.yaml', text)
        atomic(ROOT / 'source.yaml', source)
        save_state(state)
        command(['systemctl', 'restart', SERVICE])
        wait_api(state)
        apply_selections(state)
    except Exception:
        for name, data in [('config.yaml', old_config), ('source.yaml', old_source), ('state.json', old_state)]:
            if data is not None:
                atomic(ROOT / name, data)
            else:
                (ROOT / name).unlink(missing_ok=True)
        command(['systemctl', 'restart' if was_active else 'stop', SERVICE], check=False)
        raise


def user_command(args, check=True):
    user = pwd.getpwnam(USER)
    env = os.environ.copy()
    env.update(HOME=user.pw_dir, USER=USER, LOGNAME=USER,
        XDG_RUNTIME_DIR=f'/run/user/{user.pw_uid}',
        DBUS_SESSION_BUS_ADDRESS=f'unix:path=/run/user/{user.pw_uid}/bus')
    return command(['runuser', '-u', USER, '--'] + args, check=check, env=env)


def system_proxy(enable):
    # Persistent shell settings affect new login shells. Existing process env cannot be rewritten.
    profile = Path('/etc/profile.d/rk5b-clash-proxy.sh')
    if enable:
        text = ('export http_proxy=http://127.0.0.1:7890\n'
            'export https_proxy=http://127.0.0.1:7890\n'
            'export all_proxy=socks5h://127.0.0.1:7890\n'
            'export HTTP_PROXY="$http_proxy" HTTPS_PROXY="$https_proxy" ALL_PROXY="$all_proxy"\n'
            f'export no_proxy={NO_PROXY}\nexport NO_PROXY="$no_proxy"\n')
    else:
        text = ('# Remove only this manager\'s proxy values from an existing shell when sourced.\n'
            'for rk5b_var in http_proxy https_proxy all_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY; do\n'
            '  eval "rk5b_value=\\${$rk5b_var-}"\n'
            '  case "$rk5b_value" in http://127.0.0.1:7890|socks5h://127.0.0.1:7890) unset "$rk5b_var";; esac\n'
            'done\nunset rk5b_var rk5b_value\n')
    atomic(profile, text, 0o644)
    envfile = Path('/etc/environment.d/90-rk5b-clash-proxy.conf')
    envfile.parent.mkdir(exist_ok=True)
    if enable:
        atomic(envfile, '\n'.join([f'{k}={v}' for k, v in {
            'http_proxy':'http://127.0.0.1:7890','https_proxy':'http://127.0.0.1:7890',
            'all_proxy':'socks5h://127.0.0.1:7890','HTTP_PROXY':'http://127.0.0.1:7890',
            'HTTPS_PROXY':'http://127.0.0.1:7890','ALL_PROXY':'socks5h://127.0.0.1:7890',
            'no_proxy':NO_PROXY,'NO_PROXY':NO_PROXY}.items()])+'\n', 0o644)
    else:
        envfile.unlink(missing_ok=True)
    for protocol in ['http', 'https', 'socks']:
        user_command(['gsettings', 'set', 'org.gnome.system.proxy.'+protocol, 'host', '127.0.0.1'])
        user_command(['gsettings', 'set', 'org.gnome.system.proxy.'+protocol, 'port', '7890'])
    user_command(['gsettings', 'set', 'org.gnome.system.proxy', 'ignore-hosts',
        "['localhost', '127.0.0.0/8', '::1', '192.168.50.0/24', '*.local']"])
    user_command(['gsettings', 'set', 'org.gnome.system.proxy', 'mode', 'manual' if enable else 'none'])
    # Existing user services pick up manager env for future activations (running apps keep old env).
    values = ['http_proxy=http://127.0.0.1:7890', 'https_proxy=http://127.0.0.1:7890',
        'all_proxy=socks5h://127.0.0.1:7890', 'no_proxy='+NO_PROXY]
    if enable:
        user_command(['systemctl', '--user', 'set-environment'] + values)
    else:
        user_command(['systemctl', '--user', 'unset-environment', 'http_proxy', 'https_proxy', 'all_proxy', 'no_proxy'])


def summary(state):
    result = {key: state[key] for key in ['lan', 'system_proxy', 'tun', 'mode']}
    result.update(running=active(), autostart=command(['systemctl', 'is-enabled', SERVICE], check=False).returncode == 0,
        proxy_port=7890, controller='127.0.0.1:9090 (SSH only)',
        subscription_configured=bool(state.get('subscription', {}).get('url')) if state.get('subscription') else False,
        rollback_pending=(ROOT/'pending.json').exists(), selections=state.get('selections', {}))
    if result['running']:
        result['version'] = api(state, '/version').get('version')
        config = api(state, '/configs')
        result['runtime'] = {'mode':config.get('mode'), 'lan':config.get('allow-lan'),
            'tun':config.get('tun',{}).get('enable'), 'proxy_port':config.get('mixed-port')}
    return result


def rollback(token):
    pending = ROOT / 'pending.json'
    if pending.exists() and json.loads(pending.read_text())['token'] == token:
        state = load_state()
        state['tun'] = False
        apply_config(state)
        pending.unlink(missing_ok=True)
        return {'tun': False, 'rolled_back': True}
    return {'rolled_back': False}


def cancel_pending():
    pending = ROOT/'pending.json'
    if pending.exists():
        token=json.loads(pending.read_text()).get('token','')
        if re.fullmatch('[0-9a-f]{24}',token):
            command(['systemctl','stop','rk5b-tun-rollback-'+token+'.timer'],check=False)
        pending.unlink(missing_ok=True)


def handle(req):
    action = req.get('action')
    state = load_state()
    if action == 'status':
        return summary(state)
    if action == 'import':
        source = req['source']
        if not isinstance(source, str) or len(source.encode()) > LIMIT:
            raise ValueError('配置过大或类型不正确')
        state['subscription'] = req.get('subscription')
        # Keep manager mode/LAN/TUN settings; selection map can be imported from the Mac.
        if isinstance(req.get('selections'), dict):
            state['selections'] = req['selections']
        apply_config(state, source)
        return summary(state)
    if action == 'update':
        subscription = state.get('subscription') or {}
        url = subscription.get('url', '')
        if urllib.parse.urlsplit(url).scheme not in ['http', 'https']:
            raise ValueError('没有可更新的订阅，请用 import --from-verge 重新导入')
        request = urllib.request.Request(url, headers={'User-Agent':subscription.get('user_agent') or 'clash-verge/v2.4.2'})
        # Prefer the working local proxy; fall back to direct network for recovery.
        proxy = urllib.request.build_opener(urllib.request.ProxyHandler({'http':'http://127.0.0.1:7890','https':'http://127.0.0.1:7890'}))
        for opener in [proxy, OPENER]:
            try:
                with opener.open(request, timeout=30) as response:
                    raw = response.read(LIMIT+1)
                if len(raw)>LIMIT:
                    raise ValueError('订阅文件超过 8 MiB')
                source = raw.decode('utf-8-sig')
                source_config(source)
                break
            except Exception:
                source = None
        if source is None:
            raise RuntimeError('订阅更新失败；原配置保持不变（地址未输出）')
        apply_config(state, source)
        return summary(state)
    if action in ['start', 'restart']:
        command(['systemctl', action, SERVICE]); wait_api(state); apply_selections(state)
        return summary(state)
    if action == 'stop':
        cancel_pending()
        if state['system_proxy']:
            system_proxy(False); state['system_proxy'] = False
        if state['tun']:
            state['tun'] = False
            # Persist TUN off for a subsequent start; no restart needed before stopping.
            atomic(ROOT/'config.yaml', render((ROOT/'source.yaml').read_text(), state))
        save_state(state)
        command(['systemctl', 'stop', SERVICE])
        return summary(state)
    if action == 'autostart':
        enable = req['enabled']
        if not isinstance(enable, bool): raise ValueError('enabled 必须为布尔值')
        command(['systemctl', 'enable' if enable else 'disable', SERVICE])
        return summary(state)
    if action == 'system-proxy':
        enable = req['enabled']
        if not isinstance(enable, bool): raise ValueError('enabled 必须为布尔值')
        if enable and not active(): raise ValueError('先 start 再开启系统代理')
        system_proxy(enable);state['system_proxy'] = enable;save_state(state)
        result = summary(state)
        result['note'] = '终端请新开登录 shell，或 source /etc/profile.d/rk5b-clash-proxy.sh；不自动修改 Docker daemon'
        return result
    if action in ['mode', 'lan', 'tun']:
        if (ROOT/'pending.json').exists():
            if action == 'tun' and req.get('enabled') is False:
                cancel_pending()
            else:
                raise ValueError('TUN 变更尚待确认/回退，请稍后再试；tun off 或 stop 可立即取消')
        if action == 'mode':
            if req.get('value') not in ['rule', 'global', 'direct']:raise ValueError('模式必须为 rule/global/direct')
            state['mode'] = req['value']
        else:
            if not isinstance(req.get('enabled'), bool):raise ValueError('enabled 必须为布尔值')
            state[action] = req['enabled']
        token = None
        if action == 'tun' and state['tun']:
            token = secrets.token_hex(12)
            atomic(ROOT/'pending.json',json.dumps({'token':token}))
            command(['systemd-run','--quiet','--unit=rk5b-tun-rollback-'+token,'--on-active=90s',
                     '/usr/local/sbin/rk5b-clash-agent','--rollback',token])
        try:
            apply_config(state)
        except Exception:
            if token:
                command(['systemctl','stop','rk5b-tun-rollback-'+token+'.timer'],check=False)
                (ROOT/'pending.json').unlink(missing_ok=True)
            raise
        result = summary(state)
        if token:result['rollback_token'] = token
        return result
    if action == 'confirm-tun':
        pending = ROOT/'pending.json'
        if not pending.exists() or json.loads(pending.read_text())['token'] != req.get('token'):
            raise ValueError('TUN 回退已执行或令牌不匹配')
        if not active() or not Path('/sys/class/net/rk5b-tun').exists() or not api(state, '/configs').get('tun',{}).get('enable'):
            raise ValueError('TUN 未运行，保留自动回退')
        command(['systemctl','stop','rk5b-tun-rollback-'+req['token']+'.timer'])
        pending.unlink()
        return summary(state)
    if action in ['groups', 'nodes', 'select', 'delay']:
        proxies = api(state, '/proxies')['proxies']
        if action == 'groups':
            return [{'name':name, 'type':value['type'], 'selected':value.get('now'), 'nodes':value['all']}
                    for name,value in proxies.items() if 'all' in value]
        if action == 'nodes':
            group=req.get('group')
            if group:
                if group not in proxies or 'all' not in proxies[group]:raise ValueError('策略组不存在')
                return {'group':group,'selected':proxies[group].get('now'),'nodes':proxies[group]['all']}
            return [{'name':name, 'type':value['type']} for name,value in proxies.items() if 'all' not in value]
        if action == 'select':
            group,node=req.get('group'),req.get('node')
            obj=proxies.get(group,{})
            if obj.get('type')!='Selector' or node not in obj.get('all',[]):raise ValueError('请选择有效的 Selector 策略组及其成员节点')
            api(state,'/proxies/'+urllib.parse.quote(group,safe=''),'PUT',{'name':node})
            state['selections'][group]=node;save_state(state)
            return {'group':group,'selected':node}
        node=req.get('node')
        if node not in proxies:raise ValueError('节点或策略组不存在')
        query=urllib.parse.urlencode({'url':'https://www.gstatic.com/generate_204','timeout':5000})
        return api(state,'/proxies/'+urllib.parse.quote(node,safe='')+'/delay?'+query,timeout=8)
    if action == 'check':
        proxy = urllib.request.build_opener(urllib.request.ProxyHandler({'https':'http://127.0.0.1:7890'}))
        try:
            start=time.monotonic()
            with proxy.open('https://www.gstatic.com/generate_204',timeout=15) as response:code=response.status
            return {'proxy_http_status':code,'elapsed_ms':round((time.monotonic()-start)*1000)}
        except Exception:raise RuntimeError('代理外网测试失败；请检查当前策略组/节点') from None
    raise ValueError('不支持的操作')


def main():
    if os.geteuid()!=0:raise RuntimeError('请通过已部署的 sudo 管理入口调用')
    ROOT.mkdir(parents=True,exist_ok=True,mode=0o700)
    with (ROOT/'.manager.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if len(sys.argv)==3 and sys.argv[1]=='--rollback' and re.fullmatch('[0-9a-f]{24}',sys.argv[2]):
            result=rollback(sys.argv[2])
        elif len(sys.argv)==1:
            raw=sys.stdin.buffer.read(LIMIT+1)
            if len(raw)>LIMIT:raise ValueError('请求过大')
            req=json.loads(raw)
            if not isinstance(req,dict):raise ValueError('请求必须为对象')
            result=handle(req)
        else:raise ValueError('参数错误')
    print(json.dumps({'ok':True,'result':result},ensure_ascii=False))


if __name__=='__main__':
    try:main()
    except Exception as exc:
        # Exceptions from parsers/subprocesses may contain source text or URLs.
        safe=str(exc) if isinstance(exc,(ValueError,RuntimeError)) and not isinstance(exc,yaml.YAMLError) else '管理操作失败；旧配置已尽可能恢复，请检查服务状态'
        print(json.dumps({'ok':False,'error':safe},ensure_ascii=False));sys.exit(1)
