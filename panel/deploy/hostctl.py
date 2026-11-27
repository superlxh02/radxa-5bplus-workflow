#!/usr/bin/python3
"""Small one-shot host adapter. No arbitrary command or path execution."""
import fcntl
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

ROOT = Path('/data/rock-panel')
CONFIG = ROOT / 'thermal.json'
PENDING = Path('/run/rock-panel-thermal.json')
PROXY_ENV = Path('/etc/profile.d/rk5b-clash-proxy.sh')
CLASH = '/usr/local/sbin/rk5b-clash-agent'
SELF = '/usr/local/sbin/rk5b-panel-hostctl'

def atomic(path, value):
    temp = path.with_name(path.name + '.tmp')
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as f:
        json.dump(value, f)
    os.replace(temp, path)

def zone():
    for p in Path('/sys/class/thermal').glob('thermal_zone*'):
        if (p/'type').read_text().strip() != 'soc-thermal':
            continue
        if (p/'trip_point_0_type').read_text().strip() != 'passive':
            raise ValueError('未识别到已验证的风扇启动阈值')
        for trip in p.glob('cdev*_trip_point'):
            if trip.read_text().strip() == '0':
                dev = p/trip.name.removesuffix('_trip_point')
                if (dev/'type').read_text().strip() == 'pwm-fan':
                    return p
    raise ValueError('没有找到 soc-thermal 与 pwm-fan 的已验证绑定')

def threshold(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value or not 40 <= value <= 60:
        raise ValueError('启动阈值必须为 40–60°C 的整数')
    p = zone()
    if (p/'policy').read_text().strip() != 'step_wise':
        raise ValueError('内核当前不在已验证的 step_wise 模式，拒绝修改')
    protected = {f.name:f.read_text() for f in p.glob('trip_point_*_temp') if f.name != 'trip_point_0_temp'}
    (p/'trip_point_0_temp').write_text(str(int(value)*1000))
    if int((p/'trip_point_0_temp').read_text()) != int(value)*1000:
        raise ValueError('阈值读回校验失败')
    if protected != {f.name:f.read_text() for f in p.glob('trip_point_*_temp') if f.name != 'trip_point_0_temp'}:
        raise ValueError('保护阈值发生意外变化')

def thermal_status():
    p = zone()
    return dict(available=True, canThreshold=True, canRestore=True, canBoost=True,
                startThreshold=int((p/'trip_point_0_temp').read_text())/1000,
                policy=(p/'policy').read_text().strip(), rpm=None,
                boostPending=PENDING.exists(), minThreshold=40, maxThreshold=60,
                note='自动散热由内核维持；增强散热仅临时降低风扇启动阈值，不改变过热保护。')

def thermal(req):
    action = req.get('action')
    if action == 'status':
        return thermal_status()
    if action in ('threshold', 'restore'):
        if PENDING.exists():
            raise ValueError('增强散热正在生效，请等待 60 秒恢复后修改')
        value = 50 if action == 'restore' else req.get('value')
        threshold(value)
        atomic(CONFIG, {'threshold': int(value)})
        return thermal_status()
    if action == 'boost':
        if PENDING.exists():
            raise ValueError('增强散热已经生效')
        previous = int((zone()/'trip_point_0_temp').read_text())//1000
        token = secrets.token_hex(12)
        atomic(PENDING, {'token': token, 'previous': previous})
        try:
            subprocess.run(['systemd-run', '--quiet', '--unit=rk5b-panel-fan-'+token,
                            '--on-active=60s', '--timer-property=AccuracySec=1s',
                            SELF, '--rollback-thermal', token], check=True, capture_output=True)
            threshold(40)
        except Exception:
            try:
                threshold(previous)
            finally:
                PENDING.unlink(missing_ok=True)
            raise
        return thermal_status()
    raise ValueError('不支持的温控操作')

def rollback(token):
    if PENDING.exists():
        state = json.loads(PENDING.read_text())
        if state.get('token') == token:
            threshold(state['previous'])
            PENDING.unlink()
    return thermal_status()

def clash(req):
    raw = json.dumps(req).encode()
    result = subprocess.run([CLASH], input=raw, capture_output=True, timeout=75)
    try:
        out = json.loads(result.stdout)
    except Exception:
        raise ValueError('Mihomo 管理入口不可用') from None
    if not out.get('ok'):
        raise ValueError(out.get('error', 'Mihomo 操作失败'))
    return out['result']

def proxy_env():
    # Read-only snapshot of the shell proxy exports; never raise for a missing
    # or unreadable file so the UI can degrade to "not configured".
    try:
        if not PROXY_ENV.is_file():
            return {'enabled': False}
        with PROXY_ENV.open('rb') as f:
            text = f.read(4096).decode('utf-8', 'replace')
        if not text.strip():
            return {'enabled': False}
        return {'enabled': True, 'path': str(PROXY_ENV), 'text': text}
    except Exception:
        return {'enabled': False}

def proxy(req):
    action = req.get('action')
    if action in {'profile-list','profile-import','profile-activate','profile-update','profile-rename','profile-remove','nodes','node-select','node-delay'}:
        import profiles
        return profiles.handle(req, clash)
    allowed = {'status','start','stop','restart','autostart','mode','system-proxy','lan','tun','select','update','delay','import','env'}
    if action not in allowed:
        raise ValueError('不支持的代理操作')
    if action == 'env':
        return proxy_env()
    out = {'action': action}
    if action == 'import':
        if not isinstance(req.get('source'), str) or not 0 < len(req['source'].encode()) <= 8*1024*1024:
            raise ValueError('配置必须为不超过 8 MiB 的 YAML 文本')
        out['source'] = req['source']
    if action in ('autostart','system-proxy','lan','tun'):
        value = req.get('value')
        if not isinstance(value, bool):
            raise ValueError('开关必须为布尔值')
        if action == 'tun' and value:
            raise ValueError('请通过现有 CLI 开启 TUN 并完成外部新 SSH 验证')
        out['enabled'] = value
    if action == 'mode':
        if req.get('value') not in ('rule','global','direct'):
            raise ValueError('模式无效')
        out['value'] = req['value']
    if action in ('select','delay'):
        for key in (('group','node') if action == 'select' else ('node',)):
            if not isinstance(req.get(key), str) or len(req[key]) > 512:
                raise ValueError('策略组或节点无效')
            out[key] = req[key]
    result = clash(out)
    if action == 'status':
        groups = clash({'action':'groups'}) if result.get('running') else []
        return dict(available=True, running=result['running'], autostart=result['autostart'],
                    mode=result['mode'], systemProxy=result['system_proxy'], lan=result['lan'], tun=result['tun'],
                    version=result.get('version',''), rollbackPending=result.get('rollback_pending',False), groups=groups)
    return result

def main():
    if os.geteuid() != 0:
        raise ValueError('需要通过受限 sudo 入口执行')
    ROOT.mkdir(parents=True, exist_ok=True)
    if len(sys.argv) == 2 and sys.argv[1] == '--apply-thermal':
        def operation():
            config = json.loads(CONFIG.read_text()) if CONFIG.exists() else {'threshold':50}
            threshold(config['threshold'])
            return thermal_status()
        module = 'thermal'
    elif len(sys.argv) == 3 and sys.argv[1] == '--rollback-thermal':
        token = sys.argv[2]
        if len(token) != 24 or any(c not in '0123456789abcdef' for c in token):
            raise ValueError('回退令牌无效')
        operation = lambda: rollback(token)
        module = 'thermal'
    else:
        if len(sys.argv) != 1:
            raise ValueError('参数无效')
        data = sys.stdin.buffer.read(9*1024*1024+1)
        if len(data) > 9*1024*1024:
            raise ValueError('请求过大')
        req = json.loads(data)
        if not isinstance(req, dict):
            raise ValueError('请求必须为对象')
        module = req.get('module')
        if module not in ('proxy','thermal'):
            raise ValueError('不支持的操作模块')
        operation = lambda: proxy(req) if module == 'proxy' else thermal(req)
    # Read-only node snapshots, latency probes and the proxy environment export
    # do not modify configuration. Keeping them outside the mutation lock
    # permits the UI's bounded pair of independent tests, without blocking
    # lifecycle/profile operations for 5s.
    if module == 'proxy' and req.get('action') in ('nodes', 'node-delay', 'env'):
        return operation()
    with Path('/run/rock-panel-'+module+'.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return operation()

if __name__ == '__main__':
    try:
        print(json.dumps({'ok':True, 'result':main()}, ensure_ascii=False))
    except Exception as e:
        print(json.dumps({'ok':False, 'error':str(e) if isinstance(e, ValueError) else '宿主操作失败，请检查服务状态'}, ensure_ascii=False))
        sys.exit(1)
