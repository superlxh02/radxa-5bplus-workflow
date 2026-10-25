#!/usr/bin/env python3
"""Explicit live-board state-changing acceptance test; finishes rule/on, LAN/TUN off."""
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
CLI=str(ROOT/'bin/rk5b+_clash')
SSH=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','rock5bplus']


def call(*args):
    result=subprocess.run([CLI,'--json',*args],capture_output=True,text=True,timeout=120)
    if result.returncode:
        raise RuntimeError(result.stderr+result.stdout)
    return json.loads(result.stdout)


def shell(code):
    return subprocess.run(SSH+[code],capture_output=True,text=True,check=True,timeout=20).stdout.strip()


assert call('check')['proxy_http_status']==204
groups=call('groups')
main=next(g for g in groups if g['name']=='节点选择')
original=main['selected']
alternative=next(node for node in main['nodes'] if node!=original)
call('select','--group','节点选择','--node',alternative)
assert call('nodes','--group','节点选择')['selected']==alternative
call('select','--group','节点选择','--node',original)
global_group=next(g for g in groups if g['name']=='GLOBAL')
assert '节点选择' in global_group['nodes']
call('select','--group','GLOBAL','--node','节点选择')
for mode in ['direct','global','rule']:
    assert call('mode',mode)['runtime']['mode']==mode
assert call('autostart','off')['autostart'] is False
assert call('autostart','on')['autostart'] is True
print('PASS: real mode/selector/autostart changes',flush=True)

assert call('lan','on')['runtime']['lan'] is True
proxy=urllib.request.build_opener(urllib.request.ProxyHandler({'https':'http://192.168.50.100:7890'}))
with proxy.open('https://www.gstatic.com/generate_204',timeout=15) as response:
    assert response.status==204
assert call('lan','off')['runtime']['lan'] is False
try:
    connection=socket.create_connection(('192.168.50.100',7890),timeout=3)
except OSError:
    pass
else:
    connection.close()
    raise AssertionError('LAN proxy still accessible after lan off')
try:
    connection=socket.create_connection(('192.168.50.100',9090),timeout=3)
except OSError:
    pass
else:
    connection.close()
    raise AssertionError('controller unexpectedly reachable from LAN')
print('PASS: LAN proxy forwarding, LAN-off isolation, controller loopback-only',flush=True)

assert call('system-proxy','on')['system_proxy'] is True
assert shell('printf %s "$http_proxy"')=='http://127.0.0.1:7890'
assert shell('gsettings get org.gnome.system.proxy mode')=="'manual'"
assert call('system-proxy','off')['system_proxy'] is False
assert shell('printf %s "${http_proxy-}"')==''
assert shell('gsettings get org.gnome.system.proxy mode')=="'none'"
print('PASS: GNOME and new SSH shell system proxy on/off',flush=True)

with tempfile.NamedTemporaryFile(mode='w',suffix='.yaml') as invalid:
    invalid.write('proxies: [invalid yaml');invalid.flush()
    failed=subprocess.run([CLI,'import','--file',invalid.name],capture_output=True,text=True,timeout=30)
    assert failed.returncode!=0
    assert call('status')['running'] is True
assert call('update')['subscription_configured'] is True
assert call('check')['proxy_http_status']==204
print('PASS: invalid import keeps running config; real subscription refresh',flush=True)

assert call('tun','on')['runtime']['tun'] is True
assert shell('test -e /sys/class/net/rk5b-tun && printf TUN_EXISTS')=='TUN_EXISTS'
assert 'rk5b-tun' in shell('ip -4 route get 1.1.1.1')
assert shell("curl --noproxy '*' -sS -o /dev/null -w '%{http_code}' --max-time 20 https://www.gstatic.com/generate_204")=='204'
assert shell('printf SSH_OK')=='SSH_OK'
assert call('tun','off')['runtime']['tun'] is False
print('PASS: TUN on/off with independent fresh SSH confirmation',flush=True)

assert call('system-proxy','on')['system_proxy'] is True
stopped=call('stop')
assert not stopped['running'] and not stopped['system_proxy'] and not stopped['tun']
assert shell('printf SSH_OK')=='SSH_OK'
assert call('start')['running'] is True
assert call('nodes','--group','节点选择')['selected']==original
assert call('autostart','on')['autostart'] is True
assert call('system-proxy','on')['system_proxy'] is True
assert call('check')['proxy_http_status']==204
print('PASS: stop clears proxy, SSH survives, start restores selections; final checks',flush=True)
print(json.dumps(call('status'),ensure_ascii=False,indent=2))
