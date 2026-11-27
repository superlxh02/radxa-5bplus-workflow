#!/usr/bin/env python3
"""Measure one live CPU-view SSE subscription; inspect only the two panel containers.

This does not stop or reconfigure containers. It reads the local users secret (admin
account), logs in for one temporary session, and runs one read-only Python sampler over SSH.
"""

import argparse
import datetime as dt
import http.cookiejar
import json
import math
import os
from pathlib import Path
import selectors
import statistics
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

import panel_auth


ROOT = Path(__file__).resolve().parents[1]
MIB = 1024 * 1024
NORMALIZATION_CORES = 8

# One docker inspect at startup, then direct cgroup/proc reads once per second.
# No docker stats polling, docker exec, or operations on unrelated containers.
REMOTE_SCRIPT = r'''
import argparse, datetime, json, os, pathlib, platform, subprocess, sys, time
p=argparse.ArgumentParser()
p.add_argument('--seconds',type=int,required=True)
args=p.parse_args()
names=['rock-panel-web','rock-panel-agent']
def emit(value):
    print(json.dumps(value,separators=(',',':')),flush=True)
def fields(path):
    return dict(line.split(None,1) for line in path.read_text().splitlines() if line.strip())
def identity(pid):
    raw=pathlib.Path('/proc',str(pid),'stat').read_text()
    return raw[raw.rfind(')')+2:].split()[19]
def descriptor(item):
    name=item['Name'].lstrip('/')
    if name not in names or not item['State']['Running'] or item['State']['Pid']<=0:
        raise RuntimeError('Panel container is missing or not running: '+name)
    pid=item['State']['Pid']
    memberships=[line.split(':',2) for line in pathlib.Path('/proc',str(pid),'cgroup').read_text().splitlines()]
    v2=next((row[2] for row in memberships if row[0]=='0' and row[1]==''),None)
    if v2 is None:
        raise RuntimeError('This sampler requires cgroup v2; no zero-valued fallback is used')
    group=pathlib.Path('/sys/fs/cgroup')/v2.lstrip('/')
    return {'name':name,'containerId':item['Id'],'imageId':item['Image'],
            'imageReference':item['Config']['Image'],'pid':pid,
            'processStartTimeTicks':identity(pid),'cgroupVersion':2,
            'cgroupPath':v2,'group':str(group)}
def sample(item):
    if identity(item['pid'])!=item['processStartTimeTicks']:
        raise RuntimeError('Panel main process identity changed during measurement')
    group=pathlib.Path(item['group'])
    cpu=fields(group/'cpu.stat')
    status=fields(pathlib.Path('/proc',str(item['pid']),'status'))
    return {'name':item['name'],'pid':item['pid'],
            'cpuTimeNs':int(cpu['usage_usec'])*1000,
            'rssBytes':int(status['VmRSS:'].split()[0])*1024,
            'rssHighWaterBytes':int(status.get('VmHWM:','0 kB').split()[0])*1024,
            'cgroupMemoryBytes':int((group/'memory.current').read_text())}
try:
    raw=subprocess.run(['docker','inspect',*names],capture_output=True,text=True,check=True,timeout=10)
    containers=[descriptor(item) for item in json.loads(raw.stdout)]
    if sorted(item['name'] for item in containers)!=sorted(names):
        raise RuntimeError('Expected exactly the two panel containers')
    emit({'kind':'metadata','kernel':platform.release(),'architecture':platform.machine(),
          'detectedLogicalCPUs':os.cpu_count(),'normalizationCores':8,
          'containers':[{k:v for k,v in item.items() if k!='group'} for item in containers]})
    start=time.monotonic_ns()
    for number in range(args.seconds+1):
        deadline=start+number*1_000_000_000
        delay=(deadline-time.monotonic_ns())/1e9
        if delay>0: time.sleep(delay)
        timestamp=time.monotonic_ns()
        emit({'kind':'sample','index':number,'monotonicNs':timestamp,
              'timeUTC':datetime.datetime.now(datetime.timezone.utc).isoformat(),
              'containers':[sample(item) for item in containers]})
except Exception as error:
    # Never dump docker inspect output, environment variables, or credentials.
    emit({'kind':'error','error':str(error)[:400]})
    sys.exit(1)
'''


def now():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat()


class PanelClient:
    def __init__(self, base):
        self.base = base.rstrip('/')
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.csrf = None

    def call(self, endpoint, data=None, absolute=False):
        headers = {}
        body = None
        if data is not None:
            body = json.dumps(data).encode()
            headers['Content-Type'] = 'application/json'
            if self.csrf:
                headers['X-CSRF-Token'] = self.csrf
        path = endpoint if absolute else '/api/v1' + endpoint
        request = urllib.request.Request(self.base + path, data=body, headers=headers)
        with self.opener.open(request, timeout=15) as response:
            return json.load(response)


class SSEConsumer:
    def __init__(self, client):
        self.request = urllib.request.Request(client.base + '/api/v1/events?view=cpu', headers={'Accept': 'text/event-stream'})
        client.jar.add_cookie_header(self.request)
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.response = None
        self.bytes = 0
        self.events = 0
        self.error = None
        self.thread = threading.Thread(target=self.run, name='panel-performance-sse', daemon=True)

    def run(self):
        try:
            response = urllib.request.urlopen(self.request, timeout=8)
            with self.lock:
                self.response = response
            if 'text/event-stream' not in response.headers.get('Content-Type', ''):
                raise RuntimeError('CPU subscription did not return an SSE stream')
            self.ready.set()
            while not self.stop.is_set():
                line = response.readline(1024 * 1024)
                if not line:
                    if not self.stop.is_set():
                        raise RuntimeError('CPU SSE subscription closed unexpectedly')
                    break
                with self.lock:
                    self.bytes += len(line)
                    if line.startswith(b'data:'):
                        self.events += 1
        except Exception as error:
            if not self.stop.is_set():
                with self.lock:
                    self.error = str(error)[:300]
        finally:
            with self.lock:
                response = self.response
            if response is not None:
                response.close()
            self.ready.set()

    def start(self):
        self.thread.start()
        if not self.ready.wait(12):
            raise RuntimeError('CPU SSE subscription did not become ready')
        state = self.snapshot()
        if state['error']:
            raise RuntimeError(state['error'])

    def close(self):
        self.stop.set()
        with self.lock:
            response = self.response
        if response is not None:
            response.close()
        self.thread.join(timeout=10)
        return not self.thread.is_alive()

    def snapshot(self):
        with self.lock:
            return {'view': 'cpu', 'receivedEvents': self.events, 'receivedBytes': self.bytes, 'error': self.error}


def run_sampler(args, consumer, report):
    command = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
               '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2',
               args.ssh_host, 'python3', '-u', '-', '--seconds', str(args.seconds)]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    selector = selectors.DefaultSelector()
    buffer = b''
    deadline = time.monotonic() + args.seconds + 30
    try:
        process.stdin.write(REMOTE_SCRIPT.encode())
        process.stdin.close()
        selector.register(process.stdout, selectors.EVENT_READ)
        ended = False
        while not ended:
            state = consumer.snapshot()
            if state['error']:
                raise RuntimeError('SSE workload failed: ' + state['error'])
            if time.monotonic() > deadline:
                raise RuntimeError('SSH sampler exceeded its measurement deadline')
            for event, _ in selector.select(timeout=1):
                chunk = os.read(event.fd, 65536)
                if not chunk:
                    ended = True
                    break
                buffer += chunk
                if len(buffer) > 1024 * 1024:
                    raise RuntimeError('SSH sampler output exceeded its framing budget')
                while b'\n' in buffer:
                    line, buffer = buffer.split(b'\n', 1)
                    if not line:
                        continue
                    value = json.loads(line)
                    kind = value.pop('kind', None)
                    if kind == 'metadata':
                        report['host'] = value
                    elif kind == 'sample':
                        report['samples'].append(value)
                    elif kind == 'error':
                        raise RuntimeError(value.get('error', 'Remote sampling failed'))
                    else:
                        raise RuntimeError('Unexpected SSH sampler record')
        returncode = process.wait(timeout=5)
        if returncode:
            # SSH diagnostics have no password/token input, but remain bounded.
            detail = process.stderr.read(4096).decode(errors='replace').strip()
            raise RuntimeError('SSH sampler exited unsuccessfully' + (': ' + detail if detail else ''))
        if len(report['samples']) != args.seconds + 1:
            raise RuntimeError('Incomplete sample window: expected a baseline and one sample each second')
    finally:
        selector.close()
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None and not stream.closed:
                stream.close()
        report['cleanup']['sshSamplerExited'] = process.poll() is not None


def distribution(values):
    ordered = sorted(values)
    return {'min': min(ordered), 'mean': statistics.mean(ordered),
            'p95': ordered[max(0, math.ceil(len(ordered) * 0.95) - 1)], 'max': max(ordered)}


def summarize(samples):
    if len(samples) < 2:
        return None
    intervals = []
    previous = samples[0]
    for sample in samples[1:]:
        elapsed = sample['monotonicNs'] - previous['monotonicNs']
        old = {item['name']: item for item in previous['containers']}
        if elapsed <= 0:
            raise RuntimeError('Non-monotonic sample timestamps')
        delta = sum(item['cpuTimeNs'] - old[item['name']]['cpuTimeNs'] for item in sample['containers'])
        if delta < 0:
            raise RuntimeError('Container CPU counters reset during measurement')
        intervals.append({'elapsedNs': elapsed, 'cpuDeltaNs': delta,
                          'wholeMachineCPUPercent': delta / elapsed / NORMALIZATION_CORES * 100})
        previous = sample
    cpu = distribution([item['wholeMachineCPUPercent'] for item in intervals])
    cpu['mean'] = sum(item['cpuDeltaNs'] for item in intervals) / sum(item['elapsedNs'] for item in intervals) / NORMALIZATION_CORES * 100
    rss = distribution([sum(item['rssBytes'] for item in sample['containers']) for sample in samples])
    memory = distribution([sum(item['cgroupMemoryBytes'] for item in sample['containers']) for sample in samples])
    return {'actualDurationSeconds': (samples[-1]['monotonicNs'] - samples[0]['monotonicNs']) / 1e9,
            'sampleCount': len(samples), 'intervalCount': len(intervals),
            'cpuWholeMachinePercent': cpu,
            'rssTotalBytes': rss, 'rssTotalMiB': {key: value / MIB for key, value in rss.items()},
            'cgroupMemoryTotalBytes': memory, 'cgroupMemoryTotalMiB': {key: value / MIB for key, value in memory.items()},
            'intervals': intervals}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=int, default=60, help='measurement interval count (default: 60)')
    parser.add_argument('--warmup', type=int, default=3, help='seconds of SSE warmup before sampling (default: 3)')
    parser.add_argument('--base-url', default='http://192.168.50.100:12345')
    parser.add_argument('--ssh-host', default='rock5bplus')
    parser.add_argument('--users-file', type=Path, default=ROOT / '.secrets/users')
    parser.add_argument('--output', type=Path, default=ROOT / 'reports/performance-60s.json')
    args = parser.parse_args()
    if not 1 <= args.seconds <= 3600 or not 0 <= args.warmup <= 30:
        parser.error('--seconds must be 1–3600 and --warmup 0–30')
    parsed = urllib.parse.urlsplit(args.base_url)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ('', '/'):
        parser.error('--base-url must be an HTTP(S) origin without credentials')
    if not args.ssh_host or args.ssh_host.startswith('-'):
        parser.error('--ssh-host must be an SSH destination')
    report = {
        'measurementStatus': 'running', 'startedAt': now(), 'endpoint': args.base_url.rstrip('/'),
        'requestedDurationSeconds': args.seconds, 'sampleIntervalSeconds': 1,
        'normalization': {'logicalCores': NORMALIZATION_CORES, 'wholeMachine100Percent': '8 logical cores fully busy',
                          'formula': 'sum(container CPU delta ns) / elapsed monotonic ns / 8 * 100'},
        'workload': {'addedCPUViewSSESubscriptions': 1, 'warmupSeconds': args.warmup,
                     'fileTransfersStarted': 0, 'containerOperationsPerformed': 0,
                     'sampler': 'one SSH connection and one remote read-only Python process; docker inspect once, then proc/cgroup reads'},
        'limitations': [
            'This is a short CPU-view monitoring sample, not a 48-hour soak or transfer-throughput test.',
            'Existing browser sessions and unrelated host workloads are not disconnected or controlled.',
            'CPU counters cover the two panel cgroups, including their healthchecks; host dockerd and sshd costs are excluded.',
            'The SSH sampler and its host sshd consume extra host resources outside those two cgroups.',
            'RSS is the sum of the two main processes and may double-count shared pages; child-process RSS is not included.',
            'cgroup memory.current additionally includes charged cache and kernel memory and is not equivalent to RSS.',
            'cgroup v2 and readable host proc/sysfs are required; missing values fail rather than becoming zero.',
        ],
        'samples': [], 'cleanup': {'sseClosed': False, 'loggedOut': False, 'sshSamplerExited': False}, 'errors': [],
    }
    client = PanelClient(args.base_url)
    consumer = None
    authenticated = False
    exitcode = 1
    try:
        report['health'] = client.call('/healthz', absolute=True)
        if report['health'].get('status') != 'ok' or not report['health'].get('goVersion'):
            raise RuntimeError('/healthz must report status=ok and its real Go version; update the deployment first')
        login = panel_auth.admin(users_file=args.users_file)
        session = client.call('/login', login)
        login = None
        client.csrf = session['csrf']
        authenticated = bool(session.get('authenticated'))
        if not authenticated:
            raise RuntimeError('Panel login did not establish a session')
        consumer = SSEConsumer(client)
        consumer.start()
        time.sleep(args.warmup)
        print('Measuring one CPU-view SSE subscription for ' + str(args.seconds) + ' seconds...', flush=True)
        run_sampler(args, consumer, report)
        report['summary'] = summarize(report['samples'])
        if not consumer.snapshot()['receivedEvents']:
            raise RuntimeError('No live SSE data was consumed')
        report['measurementStatus'] = 'completed'
        eligible = args.seconds >= 600
        report['budgetAssessmentEligible'] = eligible
        report['budgetChecks'] = {
            'cpuMeanWholeMachineAtMost1Percent': report['summary']['cpuWholeMachinePercent']['mean'] <= 1.0,
            'rssPeakAtMost128MiB': report['summary']['rssTotalBytes']['max'] <= 128 * MIB,
        } if eligible else None
        exitcode = 0
    except (Exception, KeyboardInterrupt) as error:
        report['measurementStatus'] = 'failed'
        report['errors'].append(str(error)[:600] or type(error).__name__)
        if len(report['samples']) >= 2:
            try:
                report['summary'] = summarize(report['samples'])
            except Exception as summary_error:
                report['errors'].append(str(summary_error)[:300])
    finally:
        if consumer is not None:
            report['sse'] = consumer.snapshot()
            try:
                report['cleanup']['sseClosed'] = consumer.close()
            except Exception as error:
                report['errors'].append('SSE cleanup: ' + str(error)[:200])
        if authenticated:
            try:
                client.call('/logout', {})
                report['cleanup']['loggedOut'] = True
            except Exception as error:
                report['errors'].append('Logout cleanup: ' + str(error)[:200])
        report['finishedAt'] = now()
        if authenticated and not all(report['cleanup'].values()):
            report['measurementStatus'] = 'failed'
            exitcode = 1
        args.output.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.output.with_suffix(args.output.suffix + '.tmp')
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        temporary.replace(args.output)
    summary = report.get('summary') or {}
    print(json.dumps({'status': report['measurementStatus'], 'report': str(args.output),
                      'goVersion': report.get('health', {}).get('goVersion'),
                      'durationSeconds': summary.get('actualDurationSeconds'),
                      'cpuWholeMachinePercent': summary.get('cpuWholeMachinePercent'),
                      'rssTotalMiB': summary.get('rssTotalMiB'),
                      'errors': report['errors']}, ensure_ascii=False, indent=2))
    return exitcode


if __name__ == '__main__':
    sys.exit(main())
