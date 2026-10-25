#!/usr/bin/env python3
"""Real-board regression. Every board fixture is under /home/dev-lxh."""
from pathlib import Path
import datetime
import json
import os
import shlex
import subprocess
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / 'operation-cli/bin/rk5b+_dev'
LOCAL_TMP = ROOT / '.rkdev/tmp'
LOCAL_TMP.mkdir(parents=True, exist_ok=True)
NAME = 'rkdev-it-' + uuid.uuid4().hex[:12]
REMOTE_TMP = '/home/dev-lxh/tmp/' + NAME
REMOTE_SOURCE = REMOTE_TMP + '/source'
REMOTE_STATE = '/home/dev-lxh/.local/state/rkdev/' + NAME
SSH = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'rock5bplus']
REPORT = {'date': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'project': NAME, 'checks': [], 'runs': []}


def remote(code):
    result = subprocess.run(SSH + ['python3 -c ' + shlex.quote(code)],
                            capture_output=True, text=True, timeout=20)
    if result.returncode:
        raise AssertionError(result.stderr)
    return result.stdout


def json_objects(text):
    values, decoder = [], json.JSONDecoder()
    text = text.strip()
    while text:
        value, end = decoder.raw_decode(text)
        values.append(value)
        text = text[end:].lstrip()
    return values


def check(name):
    REPORT['checks'].append(name)
    print('PASS:', name, flush=True)


def execute(config, *args, success=True, timeout=90):
    result = subprocess.run([str(CLI), *args, '--config', str(config)],
                            capture_output=True, text=True, timeout=timeout)
    if (result.returncode == 0) != success:
        raise AssertionError(f'{args} exit={result.returncode}\n{result.stdout}\n{result.stderr}')
    return json_objects(result.stdout) if result.stdout.strip() else []


def save(config_path, value):
    config_path.write_text(json.dumps(value, indent=2) + '\n')


def latest_result(source):
    run_id = json.loads((source / '.rkdev/latest.json').read_text())['run_id']
    result = json.loads((source / '.rkdev/runs' / run_id / 'result.json').read_text())
    REPORT['runs'].append({'run_id': run_id, 'status': result['status'], 'source_digest': result.get('source_digest')})
    return result


try:
    with tempfile.TemporaryDirectory(prefix=NAME + '-', dir=LOCAL_TMP) as directory:
        source = Path(directory)
        config_path = source / '.rkdev.json'
        config = {
            'version': 1, 'name': NAME, 'remote_dir': REMOTE_SOURCE,
            'commands': {'build': ['mkdir -p build; cp value.txt build/value.txt'],
                         'test': ["python3 -c \"from pathlib import Path; assert Path('build/value.txt').read_text().strip() == 'pass'\""],
                         'run': ['cat build/value.txt']},
            'artifacts': ['build/value.txt'], 'timeout': 30, 'env': {}, 'exclude': []}
        save(config_path, config)
        (source / 'value.txt').write_text('pass\n')
        assert execute(config_path, 'doctor')[0]['ok']
        check('home-on-data-device and mandatory read-only sandbox')
        first = execute(config_path, 'push')[0]
        second = execute(config_path, 'push')[0]
        assert first['uploaded'] == 2 and second['uploaded'] == 0
        check('initial and incremental source push')
        execute(config_path, 'cycle')
        result = latest_result(source)
        assert result['status'] == 'passed' and all(s['status'] == 'passed' for s in result['stages'])
        assert result.get('environment', {}).get('board')
        check('build-test-run and verified artifact collection')

        remote(f"from pathlib import Path; Path({REMOTE_SOURCE!r}, 'remote.txt').write_text('remote\\n')")
        execute(config_path, 'push', success=False)
        (source / 'local.txt').write_text('local\n')
        execute(config_path, 'pull')
        assert (source / 'remote.txt').read_text() == 'remote\n' and (source / 'local.txt').read_text() == 'local\n'
        execute(config_path, 'push')
        check('remote edit protection and non-overlapping three-way pull')

        (source / 'value.txt').write_text('local-change\n')
        remote(f"from pathlib import Path; Path({REMOTE_SOURCE!r}, 'value.txt').write_text('remote-change\\n')")
        execute(config_path, 'pull', success=False)
        assert (source / 'value.txt').read_text() == 'local-change\n'
        (source / 'value.txt').write_text('remote-change\n')
        execute(config_path, 'pull')
        (source / 'value.txt').write_text('pass\n')
        execute(config_path, 'push')
        check('same-file conflict refuses overwrite')

        remote(f"from pathlib import Path; Path({REMOTE_SOURCE!r}, 'remote-only.txt').write_text('roundtrip\\n')")
        execute(config_path, 'cycle', '--mode', 'remote')
        assert latest_result(source)['status'] == 'passed'
        execute(config_path, 'pull')
        assert (source / 'remote-only.txt').read_text() == 'roundtrip\n'
        check('remote development mode and source return')

        config['commands']['test'] = ['exit 7']
        save(config_path, config)
        execute(config_path, 'cycle', success=False)
        failed = latest_result(source)
        assert failed['status'] == 'failed' and failed['stages'][-1]['commands'][-1]['exit_code'] == 7
        check('test failure retains exit 7 and automatically collects evidence')

        config['timeout'] = 3
        config['commands']['test'] = ['sleep 30']
        save(config_path, config)
        execute(config_path, 'cycle', success=False)
        assert latest_result(source)['status'] == 'timeout'
        check('total timeout terminates task and returns failure evidence')

        config['timeout'] = 60
        save(config_path, config)
        detached = execute(config_path, 'cycle', '--detach')[-1]
        run_id = detached['run_id']
        time.sleep(1)
        current = execute(config_path, 'status', run_id)[0]
        assert current['status'] in ('queued', 'running')
        execute(config_path, 'push', success=False)
        execute(config_path, 'cancel', run_id)
        terminal = execute(config_path, 'wait', run_id, success=False)[0]
        assert terminal['status'] == 'cancelled'
        execute(config_path, 'collect', run_id)
        check('detached execution, reconnect, project lock and cancellation')

        config['commands']['test'] = ["python3 -c \"import os; from pathlib import Path; p=Path(os.environ['TMPDIR']); assert str(p).startswith('/home/dev-lxh/tmp/'); (p/'ok').write_text('ok'); assert not os.access('/tmp', os.W_OK); assert not os.access('/dev/shm', os.W_OK); assert not Path('/run/docker.sock').exists()\""]
        save(config_path, config)
        execute(config_path, 'cycle')
        assert latest_result(source)['status'] == 'passed'
        check('task temp stays in home and system temp/socket paths are read-only or hidden')

        original = config['remote_dir']
        config['remote_dir'] = REMOTE_TMP + '/escape'
        remote(f"from pathlib import Path; Path({config['remote_dir']!r}).symlink_to('/tmp', target_is_directory=True)")
        save(config_path, config)
        execute(config_path, 'doctor', success=False)
        config['remote_dir'] = original
        save(config_path, config)
        check('symlink escape is rejected before any write')
        REPORT['status'] = 'passed'
finally:
    # Cleanup names are generated here and never come from project configuration.
    remote(f"import shutil; shutil.rmtree({REMOTE_TMP!r},ignore_errors=True); shutil.rmtree({REMOTE_STATE!r},ignore_errors=True)")
    output = ROOT / '.rkdev/reports/dev-integration.json'
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(REPORT, ensure_ascii=False, indent=2) + '\n')
    print('Report:', output, flush=True)
