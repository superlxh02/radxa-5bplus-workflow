#!/usr/bin/env python3
"""Validate the host thermal lease; optionally restart only rock-panel-agent.

The only thermal write is the documented boost API. Unknown states are reported,
never force-restored by this test. Run only when a 60-second boost is intended.
"""
import argparse
from datetime import datetime
import http.cookiejar
import json
from pathlib import Path
import subprocess
import time
import urllib.request
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
READ_THERMAL = r'''
import json
from pathlib import Path
matches = []
for p in Path('/sys/class/thermal').glob('thermal_zone*'):
    if (p/'type').read_text().strip() != 'soc-thermal':
        continue
    if (p/'trip_point_0_type').read_text().strip() != 'passive':
        raise RuntimeError('unexpected soc trip type')
    for t in p.glob('cdev*_trip_point'):
        dev = p/t.name.removesuffix('_trip_point')
        if t.read_text().strip() == '0' and (dev/'type').read_text().strip() == 'pwm-fan':
            matches.append((p, dev))
if len(matches) != 1:
    raise RuntimeError('expected one verified soc-thermal / pwm-fan binding')
p, dev = matches[0]
print(json.dumps(dict(zone=str(p), coolingDevice=str(dev.resolve()),
    startThreshold=int((p/'trip_point_0_temp').read_text())/1000,
    policy=(p/'policy').read_text().strip(),
    protectedTrips={t.name:int(t.read_text()) for t in p.glob('trip_point_*_temp') if t.name != 'trip_point_0_temp'},
    boostPending=Path('/run/rock-panel-thermal.json').exists())))
'''


def stamp():
    return datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--restart-agent', action='store_true')
    parser.add_argument('--base', default='http://192.168.50.100:12345')
    parser.add_argument('--ssh-host', default='rock5bplus')
    args = parser.parse_args()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    csrf = ''
    logged_in = False
    report = dict(status='running', endpoint=args.base, startedAt=stamp(),
                  restartRequested=args.restart_agent, samples=[])
    lease_start = None

    def call(path, body=None):
        headers = {'Content-Type': 'application/json'}
        if csrf:
            headers['X-CSRF-Token'] = csrf
        req = urllib.request.Request(args.base.rstrip('/')+'/api/v1'+path,
                                     data=None if body is None else json.dumps(body).encode(), headers=headers)
        with opener.open(req, timeout=30) as response:
            return json.load(response)

    def read_raw(timeout=12):
        result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
                                 args.ssh_host, 'python3', '-'], input=READ_THERMAL,
                                text=True, capture_output=True, check=True, timeout=timeout)
        return json.loads(result.stdout)

    def check_protection(value):
        assert value['zone'] == report['before']['zone'], 'thermal zone identity changed'
        assert value['coolingDevice'] == report['before']['coolingDevice'], 'fan binding changed'
        assert value['policy'] == report['before']['policy'] == 'step_wise', 'governor changed'
        assert value['protectedTrips'] == report['before']['protectedTrips'], 'protected trips changed'

    failure = None
    try:
        session = call('/login', {'password': (ROOT/'.secrets/password').read_text().strip()})
        csrf = session['csrf']
        logged_in = True
        control = call('/thermal/control')
        assert control.get('available') and control.get('canBoost'), 'boost is unavailable'
        assert not control.get('boostPending'), 'an existing lease is pending; no action taken'
        before = read_raw()
        report['before'] = before
        assert not before['boostPending'], 'raw pending marker already exists; no action taken'
        assert before['policy'] == 'step_wise', 'unexpected governor; no action taken'
        assert before['startThreshold'] == control['startThreshold'], 'API / sysfs disagree'
        lease_start = time.monotonic()
        report['boostRequestedAt'] = stamp()
        boosted = call('/thermal/control', {'action': 'boost'})
        report['boostResponse'] = {k:boosted.get(k) for k in ('startThreshold', 'policy', 'boostPending')}
        current = read_raw()
        check_protection(current)
        assert current['startThreshold'] == 40 and current['boostPending'], 'boost did not take effect'
        report['boosted'] = current
        if args.restart_agent:
            restart_at = time.monotonic()
            result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
                                     args.ssh_host, 'docker', 'restart', 'rock-panel-agent'],
                                    text=True, capture_output=True, check=True, timeout=25)
            assert result.stdout.strip() == 'rock-panel-agent', 'unexpected restart response'
            report['restart'] = dict(container='rock-panel-agent', at=stamp(),
                                     elapsedSeconds=round(time.monotonic()-restart_at, 3), completed=True)
        deadline = lease_start + 75
        while True:
            remaining = deadline-time.monotonic()
            assert remaining > 0, 'host lease failed to restore within 75 seconds'
            current = read_raw(timeout=min(12, max(1, remaining)))
            check_protection(current)
            elapsed = time.monotonic()-lease_start
            report['samples'].append(dict(elapsedSeconds=round(elapsed, 3),
                                           startThreshold=current['startThreshold'],
                                           boostPending=current['boostPending']))
            if current['startThreshold'] == before['startThreshold'] and not current['boostPending']:
                report['after'] = current
                report['actualElapsedSeconds'] = round(elapsed, 3)
                break
            assert current['startThreshold'] in (40, before['startThreshold']), 'unexpected threshold; no forced write attempted'
            time.sleep(min(2, max(0, deadline-time.monotonic())))
        assert report['actualElapsedSeconds'] <= 75, 'restore exceeded lease test deadline'
        report['status'] = 'passed'
    except Exception as exc:
        failure = exc
        report['status'] = 'failed'
        report['error'] = str(exc)
        if lease_start is not None:
            report['actualElapsedSeconds'] = round(time.monotonic()-lease_start, 3)
        try:
            report['lastReadOnlyState'] = read_raw()
        except Exception as read_error:
            report['lastReadOnlyError'] = str(read_error)
    finally:
        if logged_in:
            try:
                call('/logout', {})
                report['loggedOut'] = True
            except Exception as exc:
                report['loggedOut'] = False
                report['logoutError'] = str(exc)
                report['status'] = 'failed'
                failure = failure or exc
        report['finishedAt'] = stamp()
        (ROOT/'reports').mkdir(exist_ok=True)
        (ROOT/'reports/thermal-lease.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
        print(json.dumps(report, ensure_ascii=False))
    if failure:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
