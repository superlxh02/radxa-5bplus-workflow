#!/usr/bin/env python3
"""Deploy only ROCK PANEL and its restricted keys; never print secret contents."""
import argparse
import getpass
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import tarfile

BASE = Path(__file__).resolve().parents[1]

def initial_users() -> str:
    """Create the account file only when no local users file exists.

    Passwords are generated unless PANEL_DEV_PASSWORD / PANEL_ADMIN_PASSWORD
    are set. The file is git-ignored and must not be printed.
    """
    dev_password = os.environ.get("PANEL_DEV_PASSWORD") or secrets.token_urlsafe(18)
    admin_password = os.environ.get("PANEL_ADMIN_PASSWORD") or secrets.token_urlsafe(18)
    accounts = [
        {"username": "dev", "password": dev_password, "role": "viewer"},
        {"username": "admin", "password": admin_password, "role": "admin"},
    ]
    return json.dumps({"users": accounts}, ensure_ascii=False) + "\n"

def run(args, **kw):
    return subprocess.run(args, check=True, **kw)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--host',default='rock5bplus')
    args=parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_.-]+',args.host):
        raise SystemExit('Invalid SSH host alias')
    image=BASE/'.build/rock-panel-image.tar'
    if not image.is_file():
        raise SystemExit('Run panel/build.sh first.')
    private=BASE/'.secrets'
    private.mkdir(mode=0o700,exist_ok=True)
    private.chmod(0o700)
    for name in ('sftp_key','control_key','perf_key'):
        p=private/name
        if not p.exists():
            run(['ssh-keygen','-q','-t','ed25519','-N','','-f',str(p),'-C','rock-panel-'+name])
    users=private/'users'
    if not users.exists():
        users.write_text(initial_users())
    users.chmod(0o600)
    hostkey=subprocess.check_output(['ssh','-o','BatchMode=yes',args.host,'cat /etc/ssh/ssh_host_ed25519_key.pub'],text=True).strip().split()
    if len(hostkey)<2 or hostkey[0]!='ssh-ed25519':
        raise SystemExit('Unexpected host public key')
    (private/'known_hosts').write_text('127.0.0.1 '+hostkey[0]+' '+hostkey[1]+'\n')
    stage='/home/dev-lxh/.cache/rock-panel-deploy'
    run(['ssh',args.host,'umask 077; mkdir -p '+shlex.quote(stage)])
    bundle=BASE/'.build/deploy.tar'
    descriptor=os.open(bundle,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW,0o600)
    os.fchmod(descriptor,0o600)
    with os.fdopen(descriptor,'wb') as output, tarfile.open(fileobj=output,mode='w') as tar:
        for name in ('sftp_key','control_key','perf_key','users','known_hosts'):
            tar.add(private/name,arcname='secrets/'+name)
        tar.add(BASE/'deploy/compose.yml',arcname='compose.yml')
        tar.add(BASE/'deploy/hostctl.py',arcname='hostctl.py')
        tar.add(BASE/'deploy/profiles.py',arcname='profiles.py')
        runner_dir=BASE.parent/'operation-cli'/'perf'/'runner'
        for runner in sorted(runner_dir.glob('*.py')):
            tar.add(runner,arcname='runner/'+runner.name)
    run(['scp','-q',str(bundle),args.host+':'+stage+'/deploy.tar'])
    run(['scp','-q',str(image),args.host+':'+stage+'/image.tar'])
    pub1=(private/'sftp_key.pub').read_text().strip()
    pub2=(private/'control_key.pub').read_text().strip()
    authscript="""from pathlib import Path
p=Path.home()/'.ssh';p.mkdir(mode=0o700,exist_ok=True)
f=p/'authorized_keys';s=f.read_text() if f.exists() else ''
lines=%s
for line in lines:
    key=' '.join(line.split()[-3:-1])
    if key not in s:s=s.rstrip()+'\\n'+line+'\\n'
f.write_text(s.lstrip('\\n'));f.chmod(0o600)
"""
    pub3=(private/'perf_key.pub').read_text().strip()
    lines=['from="127.0.0.1,::1",restrict,command="internal-sftp" '+pub1,
           'from="127.0.0.1,::1",restrict,command="sudo -n /usr/local/sbin/rk5b-panel-hostctl" '+pub2,
           'from="127.0.0.1,::1",restrict,command="/home/dev-lxh/.local/bin/rkperf-runner rpc" '+pub3]
    authscript=authscript%repr(lines)
    run(['ssh',args.host,'python3 -'],input=authscript.encode())
    script="""set -eu
umask 077
install -d -m 0755 /data/rock-panel
install -d -m 0700 /data/rock-panel/secrets
tar --no-same-owner -xf /home/dev-lxh/.cache/rock-panel-deploy/deploy.tar -C /data/rock-panel
chown -R root:root /data/rock-panel/secrets
chmod 0400 /data/rock-panel/secrets/*
chown root:10000 /data/rock-panel/secrets/users
chmod 0440 /data/rock-panel/secrets/users
install -o root -g root -m 0755 /data/rock-panel/hostctl.py /usr/local/sbin/rk5b-panel-hostctl
install -o root -g root -m 0644 /data/rock-panel/profiles.py /usr/local/sbin/profiles.py
install -d -o dev-lxh -g dev-lxh -m 0755 /home/dev-lxh/.local/lib/rkperf/panel
install -o dev-lxh -g dev-lxh -m 0644 /data/rock-panel/runner/*.py /home/dev-lxh/.local/lib/rkperf/panel/
install -d -o dev-lxh -g dev-lxh -m 0755 /home/dev-lxh/.local/bin
printf '%s\n' '#!/bin/sh' 'exec python3 /home/dev-lxh/.local/lib/rkperf/panel/rkperf_runner.py "$@"' > /home/dev-lxh/.local/bin/rkperf-runner
chown dev-lxh:dev-lxh /home/dev-lxh/.local/bin/rkperf-runner
chmod 0755 /home/dev-lxh/.local/bin/rkperf-runner
if [ -x /usr/bin/tcpdump ]; then
  install -d -m 0755 /usr/local/libexec/rk5b-perf
  install -o root -g root -m 0755 /usr/bin/tcpdump /usr/local/libexec/rk5b-perf/tcpdump
  if command -v setcap >/dev/null 2>&1; then setcap cap_net_raw+ep /usr/local/libexec/rk5b-perf/tcpdump; fi
fi
printf '%s\\n' 'dev-lxh ALL=(root) NOPASSWD: /usr/local/sbin/rk5b-panel-hostctl' > /etc/sudoers.d/91-rk5b-panel
chmod 0440 /etc/sudoers.d/91-rk5b-panel
visudo -cf /etc/sudoers.d/91-rk5b-panel
install -d -m 0755 /etc/systemd/system/rk5b-fan-threshold.service.d
printf '%s\\n' '[Service]' 'ExecStart=' 'ExecStart=/usr/local/sbin/rk5b-panel-hostctl --apply-thermal' > /etc/systemd/system/rk5b-fan-threshold.service.d/rock-panel.conf
systemctl daemon-reload
if docker image inspect rock-panel:current >/dev/null 2>&1; then docker tag rock-panel:current rock-panel:previous; fi
docker load -i /home/dev-lxh/.cache/rock-panel-deploy/image.tar
docker tag rock-panel:0.3.0 rock-panel:current
cd /data/rock-panel
docker compose up -d --wait --wait-timeout 90
rm -f /home/dev-lxh/.cache/rock-panel-deploy/deploy.tar /home/dev-lxh/.cache/rock-panel-deploy/image.tar
docker compose ps
"""
    check=subprocess.run(['ssh','-T',args.host,'sudo -n /bin/sh -c true'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    if check.returncode==0:
        run(['ssh','-T',args.host,'sudo -n /bin/sh -s'],input=script.encode())
    else:
        pw=os.environ.get('ROCK_PANEL_SUDO_PASSWORD') or getpass.getpass('Board sudo password: ')
        run(['ssh','-T',args.host,"sudo -k -S -p '' /bin/sh -s"],input=pw.encode()+b'\n'+script.encode())
    bundle.unlink(missing_ok=True)
    print('Deployed: http://192.168.50.100:12345')
    print('Users file (local): '+str(users)+' (content not printed)')

if __name__=='__main__':
    main()
