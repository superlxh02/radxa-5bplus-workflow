#!/usr/bin/env python3
"""Board-side, standard-library-only project executor for rkdev.

The public protocol is one JSON line on stdin, followed by a tar stream for push.
All persistent state and writable sandbox paths are confined to the board home.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import glob
import hashlib
import json
import os
import platform
from pathlib import Path
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid

from rkdev_common import (checked_path, digest, ensure_home, execution_policy, file_info, manifest,
                          safe_relpath, validate_config)

HOME = Path('/home/dev-lxh')
TMP = HOME / 'tmp'
STATE = HOME / '.local/state/rkdev'
RESOLV_CONF = Path('/etc/resolv.conf')
RUN_ID = re.compile(r'^[a-zA-Z0-9_-]{1,100}$')
RESERVED_ENV = {'HOME', 'USER', 'LOGNAME', 'TMPDIR', 'TMP', 'TEMP', 'GOTMPDIR',
                'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR', 'XDG_STATE_HOME',
                'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'GOCACHE', 'GOPATH', 'CARGO_HOME',
                'RUSTUP_HOME', 'PIP_CACHE_DIR', 'npm_config_cache', 'CCACHE_DIR'}
MAX_REQUEST = 64 * 1024 * 1024


def storage_is_separate():
    ensure_home(HOME, allow_home=True)
    return HOME.stat().st_dev != Path('/').stat().st_dev


def ensure_storage():
    if not storage_is_separate():
        raise ValueError('home 未挂载到独立数据盘；拒绝写入系统盘')


def mkdir(path: Path, mode=0o700) -> Path:
    ensure_storage()
    ensure_home(path)
    path.mkdir(parents=True, exist_ok=True, mode=mode)
    ensure_home(path)
    if not path.is_dir():
        raise ValueError(f'不是目录: {path}')
    return path


def temporary(prefix='rkdev-'):
    mkdir(TMP)
    return tempfile.TemporaryDirectory(prefix=prefix, dir=str(TMP))


def atomic_json(path: Path, value):
    ensure_home(path)
    mkdir(path.parent)
    mkdir(TMP)
    fd, temporary_name = tempfile.mkstemp(prefix='rkdev-json-', dir=str(TMP))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary_name)


def read_json(path: Path):
    ensure_home(path)
    with path.open(encoding='utf-8') as stream:
        return json.load(stream)


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def config_for(request):
    config = validate_config(request.get('config'))
    ensure_home(Path(config['remote_dir']))
    if RESERVED_ENV.intersection(config['env']):
        raise ValueError('env 不能覆盖执行器 HOME、临时目录、缓存或运行时目录变量')
    return config


def project_state(config):
    root = mkdir(STATE / config['name'])
    binding = root / 'project.json'
    if binding.exists():
        saved = read_json(binding)
        if saved.get('remote_dir') != config['remote_dir']:
            raise ValueError('项目名称已绑定其他 remote_dir，请使用不同项目名')
    return root


def register_project(config):
    """Prevent aliases or overlapping source roots from bypassing project locks."""
    mkdir(STATE)
    lock = STATE / 'registry.lock'
    ensure_home(lock)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        registry_path = STATE / 'registry.json'
        registry = read_json(registry_path) if registry_path.exists() else {}
        if not isinstance(registry, dict):
            raise ValueError('项目 registry 格式不合法')
        # Import bindings from installations that predate the global registry.
        for directory in STATE.iterdir():
            if directory.is_dir() and (directory / 'project.json').is_file():
                saved = read_json(directory / 'project.json')
                name, remote = saved.get('name'), saved.get('remote_dir')
                if not isinstance(name, str) or not isinstance(remote, str):
                    raise ValueError('项目绑定记录不合法')
                if name in registry and registry[name] != remote:
                    raise ValueError('项目 registry 与绑定记录冲突: ' + name)
                registry[name] = remote
        new_parts = Path(config['remote_dir']).parts
        for name, remote in registry.items():
            if not isinstance(remote, str):
                raise ValueError('项目 registry 路径不合法')
            if name == config['name'] and remote == config['remote_dir']:
                continue
            old_parts = Path(remote).parts
            overlaps = (new_parts[:len(old_parts)] == old_parts
                        or old_parts[:len(new_parts)] == new_parts)
            if name == config['name'] or overlaps:
                raise ValueError('项目名称或远端目录已绑定，目录不能重叠: ' + name + ' → ' + remote)
        registry[config['name']] = config['remote_dir']
        atomic_json(registry_path, registry)
    finally:
        os.close(fd)


@contextlib.contextmanager
def lock_project(config, nonblocking=True):
    root = project_state(config)
    lock_path = root / 'project.lock'
    ensure_home(lock_path)
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
        except BlockingIOError:
            raise ValueError('项目正有上传、导出或构建任务运行；请先查看 status') from None
        register_project(config)
        binding = root / 'project.json'
        if binding.exists():
            project_state(config)
        else:
            atomic_json(binding, {'name': config['name'], 'remote_dir': config['remote_dir']})
        yield fd
    finally:
        os.close(fd)


def source_manifest(config):
    root = Path(config['remote_dir'])
    ensure_home(root)
    if not root.exists():
        return {}
    if not root.is_dir():
        raise ValueError('remote_dir 必须是目录')
    return manifest(root, config['exclude'])


def validate_manifest(value):
    if not isinstance(value, dict) or len(value) > 100000:
        raise ValueError('manifest 必须是最多 100000 个文件的对象')
    clean = {}
    for relative, entry in value.items():
        relative = safe_relpath(relative)
        if not isinstance(entry, dict) or set(entry) != {'sha256', 'size', 'mode'}:
            raise ValueError(f'manifest 条目不合法: {relative}')
        if (not isinstance(entry['sha256'], str)
                or not re.fullmatch('[0-9a-f]{64}', entry['sha256'])
                or type(entry['size']) is not int or entry['size'] < 0
                or type(entry['mode']) is not int or not 0 <= entry['mode'] <= 0o777):
            raise ValueError(f'manifest 摘要、大小或权限不合法: {relative}')
        clean[relative] = dict(entry)
    return clean


def sha256(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def extract_delta(stream, root, expected):
    """Accept exactly the expected regular files, with no links or tar aliases."""
    seen = set()
    with tarfile.open(fileobj=stream, mode='r|*') as archive:
        for member in archive:
            relative = safe_relpath(member.name)
            if not member.isfile() or relative in seen or relative not in expected:
                raise ValueError(f'tar 中有未声明、重复或非普通文件: {member.name}')
            entry = expected[relative]
            if member.size != entry['size']:
                raise ValueError(f'tar 文件大小不匹配: {relative}')
            destination = checked_path(root, relative)
            mkdir(destination.parent)
            content = archive.extractfile(member)
            if content is None:
                raise ValueError(f'tar 文件不可读取: {relative}')
            with content, destination.open('xb') as output:
                shutil.copyfileobj(content, output, length=1024 * 1024)
            destination.chmod(entry['mode'])
            if sha256(destination) != entry['sha256']:
                raise ValueError(f'tar 文件摘要不匹配: {relative}')
            seen.add(relative)
    if seen != set(expected):
        raise ValueError('tar 缺少差量文件: ' + ', '.join(sorted(set(expected) - seen)))


def push(request, stream):
    config = config_for(request)
    proposed = validate_manifest(request.get('manifest'))
    deletions = request.get('delete', [])
    if not isinstance(deletions, list) or len(deletions) != len(set(deletions)):
        raise ValueError('delete 必须是不重复的相对路径数组')
    deletions = {safe_relpath(value) for value in deletions}
    with lock_project(config):
        current = source_manifest(config)
        if request.get('expected_digest') != digest(current):
            raise ValueError('远端源码已变化；请先检查差异，不能覆盖')
        if set(current) - set(proposed) != deletions:
            raise ValueError('delete 必须准确声明新版 manifest 删除的所有旧文件')
        changed = {key: value for key, value in proposed.items() if current.get(key) != value}
        source = Path(config['remote_dir'])
        for relative in set(proposed) | deletions:
            destination = checked_path(source, relative)
            if relative in changed and destination.is_dir():
                raise ValueError('暂不支持目录转换为文件，请单独整理后同步: ' + relative)
        for relative in proposed:
            if any(parent.as_posix() in proposed for parent in Path(relative).parents
                   if parent.as_posix() != '.'):
                raise ValueError('manifest 文件与目录路径冲突: ' + relative)
        mkdir(TMP)
        stage = Path(tempfile.mkdtemp(prefix='rkdev-push-', dir=str(TMP)))
        cleanup_stage = True
        try:
            incoming = mkdir(stage / 'incoming')
            rollback = mkdir(stage / 'rollback')
            extract_delta(stream, incoming, changed)
            if manifest(incoming, config['exclude']) != changed:
                raise ValueError('推送文件命中 exclude，或 manifest 与实际文件不一致')
            if digest(source_manifest(config)) != digest(current):
                raise ValueError('传输期间远端源码变化；未写入源码')
            mkdir(source)
            backed_up = []
            # Complete the backup before deleting or replacing any source file.
            for relative in sorted(set(changed) | deletions):
                destination = checked_path(source, relative)
                if destination.exists():
                    if not destination.is_file():
                        raise ValueError('目标不是普通文件: ' + relative)
                    backup = checked_path(rollback, relative)
                    mkdir(backup.parent)
                    shutil.copy2(destination, backup)
                    if file_info(backup) != current[relative]:
                        raise ValueError('备份期间源码变化，未修改源码: ' + relative)
                    backed_up.append(relative)
            if source_manifest(config) != current:
                raise ValueError('备份期间源码变化；未写入源码')
            created_dirs = []
            def make_parents(parent):
                missing = []
                while parent != source and not parent.exists():
                    missing.append(parent)
                    parent = parent.parent
                for directory in reversed(missing):
                    mkdir(directory)
                    created_dirs.append(directory)
            try:
                # File-to-directory transitions require deletions before installs.
                for relative in sorted(deletions, key=lambda value: (-value.count('/'), value)):
                    checked_path(source, relative).unlink()
                for relative in sorted(changed, key=lambda value: (value.count('/'), value)):
                    destination = checked_path(source, relative)
                    make_parents(destination.parent)
                    os.replace(checked_path(incoming, relative), destination)
                actual = source_manifest(config)
                if actual != proposed:
                    raise ValueError('写入后 manifest 不一致，正在回滚')
            except BaseException as original_error:
                try:
                    # Remove installed files before reversing newly created directories.
                    for relative in sorted(changed, key=lambda value: (-value.count('/'), value)):
                        destination = checked_path(source, relative)
                        if destination.is_file():
                            destination.unlink()
                    for directory in reversed(created_dirs):
                        directory.rmdir()
                    for relative in backed_up:
                        destination = checked_path(source, relative)
                        mkdir(destination.parent)
                        os.replace(checked_path(rollback, relative), destination)
                    if source_manifest(config) != current:
                        raise ValueError('回滚后源码校验不一致')
                except BaseException as recovery_error:
                    cleanup_stage = False
                    raise ValueError(f'推送失败且自动回滚未完成；备份保留于 {rollback}；'
                                     f'原错误: {original_error}；回滚错误: {recovery_error}') from recovery_error
                raise
        finally:
            if cleanup_stage:
                shutil.rmtree(stage)
    return {'manifest': actual, 'digest': digest(actual)}


def run_path(config, run_id):
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise ValueError('run_id 格式不合法')
    return ensure_home(project_state(config) / 'runs' / run_id)


def environment(config, task_tmp):
    cache = mkdir(HOME / '.cache/rkdev')
    runtime = mkdir(task_tmp / 'runtime')
    values = {
        'PATH': str(HOME / '.cargo/bin') + ':/usr/local/bin:/usr/bin:/bin',
        'HOME': str(HOME), 'USER': 'dev-lxh', 'LOGNAME': 'dev-lxh',
        'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
        'TMPDIR': str(task_tmp), 'TMP': str(task_tmp), 'TEMP': str(task_tmp),
        'GOTMPDIR': str(task_tmp), 'XDG_CACHE_HOME': str(cache),
        'XDG_RUNTIME_DIR': str(runtime), 'XDG_STATE_HOME': str(HOME / '.local/state'),
        'XDG_CONFIG_HOME': str(HOME / '.config'), 'XDG_DATA_HOME': str(HOME / '.local/share'),
        'PIP_CACHE_DIR': str(mkdir(cache / 'pip')), 'npm_config_cache': str(mkdir(cache / 'npm')),
        'CCACHE_DIR': str(mkdir(cache / 'ccache')),
        'GOCACHE': str(mkdir(cache / 'go-build')), 'GOPATH': str(HOME / 'go'),
        'CARGO_HOME': str(HOME / '.cargo'), 'RUSTUP_HOME': str(HOME / '.rustup'),
    }
    values.update(config['env'])
    return values


def launcher_environment():
    # Configured loader/shell variables must only reach the sandbox child.
    return {'PATH': '/usr/bin:/bin', 'HOME': str(HOME), 'LANG': 'C.UTF-8',
            'TMPDIR': str(TMP), 'TMP': str(TMP), 'TEMP': str(TMP)}


def runtime_mask(empty, env=None):
    try:
        relative = RESOLV_CONF.resolve().relative_to('/run')
    except ValueError:
        return empty
    if not RESOLV_CONF.is_file():
        raise ValueError('沙箱 DNS 解析配置不是普通文件')
    content = RESOLV_CONF.read_bytes()
    task_tmp = ensure_home(Path((env or {}).get('TMPDIR', str(TMP))))
    if not task_tmp.is_relative_to(TMP):
        raise ValueError('沙箱 DNS 临时目录必须位于 home/tmp 内')
    key = hashlib.sha256(relative.as_posix().encode() + b'\0' + content).hexdigest()
    mask = mkdir(task_tmp / '.rkdev-run-mask' / key)
    destination = ensure_home(checked_path(mask, relative.as_posix()))
    if destination.is_file() and destination.read_bytes() == content:
        return mask
    mkdir(destination.parent)
    fd, temporary_name = tempfile.mkstemp(prefix='rkdev-resolver-', dir=str(task_tmp))
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
        os.chmod(temporary_name, 0o400)
        os.replace(temporary_name, destination)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary_name)
    return mask


def sandbox_command(command, work, empty, env=None):
    executable = shutil.which('bwrap')
    if not executable:
        raise ValueError('缺少 bwrap；执行器不会在无沙箱状态运行命令')
    run_mask = runtime_mask(empty, env)
    arguments = [executable, '--ro-bind', '/', '/', '--bind', str(HOME), str(HOME),
                 '--ro-bind', str(run_mask), '/run', '--ro-bind', str(empty), '/tmp',
                 '--dev', '/dev', '--ro-bind', str(empty), '/dev/shm', '--remount-ro', '/dev',
                 '--unshare-pid', '--proc', '/proc', '--die-with-parent', '--new-session',
                 '--chdir', str(work), '--clearenv']
    for key, value in (env or {}).items():
        arguments.extend(['--setenv', key, value])
    return arguments + ['--', '/bin/sh', '-c', command]


def empty_mask():
    path = mkdir(TMP / '.rkdev-empty')
    if any(path.iterdir()):
        raise ValueError('沙箱遮蔽目录不是空目录')
    path.chmod(0o500)
    return path


def check_stop(run, deadline):
    if (run / 'cancel').exists():
        return 'cancelled'
    if time.monotonic() >= deadline:
        return 'timeout'
    return None


def stop_process(process):
    if process.poll() is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def task_command(command, work, mask, env, policy):
    if policy['enabled']:
        return sandbox_command(command, work, mask, env)
    ensure_home(work)
    return ['/bin/sh', '-c', command]


def execute_command(argv, cwd, env, log, run, deadline, sandbox_enabled=True):
    ensure_home(Path(cwd))
    process_env = launcher_environment() if sandbox_enabled else env
    process = subprocess.Popen(argv, cwd=str(cwd), env=process_env, stdin=subprocess.DEVNULL,
                               stdout=log, stderr=subprocess.STDOUT,
                               start_new_session=True, close_fds=True)
    try:
        while process.poll() is None:
            reason = check_stop(run, deadline)
            if reason:
                stop_process(process)
                return process.returncode, reason
            time.sleep(0.1)
        return process.returncode, None
    except BaseException:
        stop_process(process)
        raise


def snapshot(config, work, run, deadline):
    source = Path(config['remote_dir'])
    source_map = source_manifest(config)
    mkdir(work)
    for relative, entry in source_map.items():
        reason = check_stop(run, deadline)
        if reason:
            raise InterruptedError(reason)
        original = checked_path(source, relative)
        target = checked_path(work, relative)
        mkdir(target.parent)
        shutil.copy2(original, target, follow_symlinks=False)
        if target.is_symlink() or sha256(target) != entry['sha256']:
            raise ValueError(f'快照期间源码变化: {relative}')
    if source_manifest(config) != source_map:
        raise ValueError('快照期间源码变化，请重试')
    return source_map


def collect_artifacts(config, work, run, deadline):
    artifacts = mkdir(run / 'artifacts')
    results = {}
    for pattern in config['artifacts']:
        found = False
        for item in sorted(work.glob(pattern)):
            relative = item.relative_to(work).as_posix()
            checked_path(work, relative)
            if item.is_dir():
                candidates = [item] + sorted(item.rglob('*'))
            else:
                candidates = [item]
            for candidate in candidates:
                reason = check_stop(run, deadline)
                if reason:
                    raise InterruptedError(reason)
                relative = candidate.relative_to(work).as_posix()
                checked_path(work, relative)
                if candidate.is_symlink():
                    raise ValueError(f'制品不接受符号链接: {relative}')
                if candidate.is_dir():
                    continue
                if not candidate.is_file():
                    raise ValueError(f'制品不是普通文件: {relative}')
                target = checked_path(artifacts, relative)
                mkdir(target.parent)
                shutil.copy2(candidate, target)
                results[relative] = {'path': 'artifacts/' + relative,
                                     'sha256': sha256(target), 'size': target.stat().st_size}
                found = True
        if not found:
            raise ValueError(f'未找到普通文件制品: {pattern}')
    entries = [results[key] for key in sorted(results)]
    # A manifest in addition to result.json makes command-line verification simple.
    checksum_path = artifacts / 'sha256'
    if 'sha256' in results:
        raise ValueError('制品路径 sha256 被执行器校验文件保留')
    with checksum_path.open('x', encoding='utf-8') as stream:
        for entry in entries:
            stream.write(entry['sha256'] + '  ' + entry['path'][len('artifacts/'):] + '\n')
    return entries


def process_identity(pid):
    try:
        text = Path(f'/proc/{int(pid)}/stat').read_text()
        fields = text.rsplit(')', 1)[1].split()
        if fields[0] == 'Z':
            return None
        return {'pid': int(pid), 'starttime': fields[19],
                'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip()}
    except (OSError, ValueError, TypeError, IndexError):
        return None


def inspect_environment(config, work, task_tmp, mask, run, deadline):
    policy = execution_policy(config)
    info = {'board': {'hostname': socket.gethostname(), 'kernel': platform.release(),
                      'machine': platform.machine(), 'python': sys.version.split()[0],
                      'cpu_count': os.cpu_count()}, 'tools': {},
            'sandbox': 'bwrap' if policy['enabled'] else 'none',
            'home': str(HOME), 'home_device': HOME.stat().st_dev}
    env = environment(config, task_tmp)
    for name, command in [('cc', 'cc --version'), ('c++', 'c++ --version'),
                          ('cmake', 'cmake --version'), ('ninja', 'ninja --version'),
                          ('rustc', 'rustc --version'), ('cargo', 'cargo --version'),
                          ('go', 'go version'), ('python3', 'python3 --version')]:
        reason = check_stop(run, deadline)
        if reason:
            raise InterruptedError(reason)
        try:
            probe = subprocess.run(task_command(command, work, mask, env, policy),
                                   env=launcher_environment() if policy['enabled'] else env,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, timeout=min(3, max(0.05, deadline-time.monotonic())),
                                   check=False)
            info['tools'][name] = {'exit_code': probe.returncode,
                'version': probe.stdout.decode(errors='replace').splitlines()[:2]}
        except subprocess.TimeoutExpired:
            info['tools'][name] = {'error': 'version probe timed out'}
    reason = check_stop(run, deadline)
    if reason:
        raise InterruptedError(reason)
    return info


def worker(run, lock_fd):
    """A detached worker owns the inherited flock for its entire lifetime."""
    ensure_storage()
    request = read_json(run / 'request.json')
    config = config_for(request)
    if run != run_path(config, run.name):
        raise ValueError('worker 状态目录不匹配')
    policy = execution_policy(config)
    result = read_json(run / 'result.json')
    result.update(execution_policy=policy, status='running', started_at=now(), worker_pid=os.getpid(),
                  stages=[], artifacts=[], worker_identity=process_identity(os.getpid()))
    atomic_json(run / 'result.json', result)
    with (run / 'task.log').open('ab', buffering=0) as log:
        mode = 'bwrap' if policy['enabled'] else 'none'
        log.write(f"[execution] sandbox={mode}; {policy['reason']}\n".encode())
    deadline = time.monotonic() + config['timeout']
    task_tmp = None
    try:
        with temporary('rkdev-task-' + run.name + '-') as tmp_name:
            task_tmp = Path(tmp_name)
            work = run / 'work'
            source_map = snapshot(config, work, run, deadline)
            if digest(source_map) != request['expected_digest']:
                raise ValueError('任务启动后源码变化，快照与 expected_digest 不一致；拒绝执行')
            atomic_json(run / 'source-manifest.json', source_map)
            result['source_digest'] = digest(source_map)
            env = environment(config, task_tmp)
            mask = empty_mask() if policy['enabled'] else None
            result['environment'] = inspect_environment(config, work, task_tmp, mask, run, deadline)
            atomic_json(run / 'result.json', result)
            with (run / 'task.log').open('ab', buffering=0) as log:
                for stage_name in request['stages']:
                    stage_result = {'stage': stage_name, 'commands': [], 'status': 'running'}
                    result['stages'].append(stage_result)
                    for command in config['commands'][stage_name]:
                        reason = check_stop(run, deadline)
                        if reason:
                            raise InterruptedError(reason)
                        log.write(('\n[' + stage_name + '] $ ' + command + '\n').encode())
                        started = now()
                        returncode, reason = execute_command(
                            task_command(command, work, mask, env, policy), work, env, log, run, deadline,
                            sandbox_enabled=policy['enabled'])
                        stage_result['commands'].append({'command': command, 'exit_code': returncode,
                                                          'started_at': started, 'finished_at': now()})
                        result['exit_code'] = returncode
                        if reason:
                            stage_result['status'] = reason
                            raise InterruptedError(reason)
                        if returncode != 0:
                            stage_result['status'] = 'failed'
                            result['status'] = 'failed'
                            result['error'] = f'{stage_name} 命令失败，退出码 {returncode}'
                            return
                        atomic_json(run / 'result.json', result)
                    stage_result['status'] = 'passed'
                    atomic_json(run / 'result.json', result)
                result['artifacts'] = collect_artifacts(config, work, run, deadline)
                result['status'] = 'passed'
                result['exit_code'] = 0
    except InterruptedError as error:
        result['status'] = str(error) if str(error) in {'timeout', 'cancelled'} else 'failed'
        result['error'] = str(error)
    except BaseException as error:
        result['status'] = 'failed'
        result['error'] = f'{type(error).__name__}: {error}'
    finally:
        for stage_result in result['stages']:
            if stage_result['status'] == 'running':
                stage_result['status'] = result['status']
        result['finished_at'] = now()
        atomic_json(run / 'result.json', result)
        os.close(lock_fd)


def start(request):
    config = config_for(request)
    stages = request.get('stages')
    if (not isinstance(stages, list) or not stages or len(stages) != len(set(stages))
            or any(stage not in {'build', 'test', 'run'} for stage in stages)):
        raise ValueError('stages 必须是 build/test/run 的非空且不重复数组')
    for stage in stages:
        if not config['commands'].get(stage):
            raise ValueError(f'项目未配置 {stage} 命令，不能视为验证成功')
    if not Path(config['remote_dir']).is_dir():
        raise ValueError('远端项目不存在，请先 push')
    policy = execution_policy(config)
    if policy['enabled'] and not shutil.which('bwrap'):
        raise ValueError('当前策略要求沙箱，但缺少 bwrap，拒绝执行')
    with lock_project(config) as lock_fd:
        current_digest = digest(source_manifest(config))
        if request.get('expected_digest', current_digest) != current_digest:
            raise ValueError('远端源码与 expected_digest 不一致；拒绝验证其他版本')
        run_id = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ_') + uuid.uuid4().hex[:12]
        run = mkdir(run_path(config, run_id))
        saved = {'config': config, 'stages': stages, 'source': request.get('source', {}),
                 'expected_digest': current_digest, 'execution_policy': policy}
        atomic_json(run / 'request.json', saved)
        initial = {'run_id': run_id, 'status': 'queued', 'created_at': now(),
                   'project': config['name'], 'stages': [], 'artifacts': [], 'exit_code': None,
                   'execution_policy': policy}
        atomic_json(run / 'result.json', initial)
        for filename in ('task.log', 'worker.log'):
            ensure_home(run / filename)
            (run / filename).touch(mode=0o600, exist_ok=False)
        try:
            with (run / 'worker.log').open('ab', buffering=0) as worker_log:
                process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()),
                                            '_worker', str(run), str(lock_fd)],
                                           stdin=subprocess.DEVNULL, stdout=worker_log, stderr=worker_log,
                                           close_fds=True, pass_fds=(lock_fd,), start_new_session=True,
                                           cwd=str(HOME))
            atomic_json(run / 'worker.json', process_identity(process.pid) or {'pid': process.pid})
        except BaseException as error:
            initial.update(status='failed', error='无法启动 worker: ' + str(error), finished_at=now())
            atomic_json(run / 'result.json', initial)
            raise
        # The child owns the same open file description; closing here preserves its lock.
    return {'run_id': run_id, 'status': 'queued', 'worker_pid': process.pid,
            'execution_policy': policy}


def refresh_result(run):
    result = read_json(run / 'result.json')
    if result['status'] not in {'queued', 'running'}:
        return result
    identity = result.get('worker_identity')
    if not identity and (run / 'worker.json').exists():
        identity = read_json(run / 'worker.json')
    if identity and process_identity(identity.get('pid')) == identity:
        return result
    if not identity:
        # A concurrent start may still be publishing its child's identity.
        age = time.time() - (run / 'result.json').stat().st_mtime
        if age < 10:
            return result
    # Once the process is gone, re-read its final status before marking interrupted.
    result = read_json(run / 'result.json')
    if result['status'] in {'queued', 'running'}:
        result.update(status='failed', reason='interrupted', finished_at=now(),
                      error='worker 已退出或开发板已重启，任务未完成', exit_code=None)
        for stage in result.get('stages', []):
            if stage.get('status') == 'running':
                stage['status'] = 'interrupted'
        atomic_json(run / 'result.json', result)
    return result


def status(request):
    config = config_for(request)
    if request.get('run_id'):
        return refresh_result(run_path(config, request['run_id']))
    runs = project_state(config) / 'runs'
    values = []
    if runs.exists():
        ensure_home(runs)
        for directory in sorted(runs.iterdir(), reverse=True):
            if RUN_ID.fullmatch(directory.name):
                values.append(refresh_result(run_path(config, directory.name)))
    return {'runs': values}


def cancel(request):
    config = config_for(request)
    run = run_path(config, request.get('run_id'))
    result = refresh_result(run)
    if result['status'] in {'queued', 'running'}:
        ensure_home(run / 'cancel')
        with (run / 'cancel').open('w', encoding='ascii') as stream:
            stream.write(now())
        return {'run_id': run.name, 'status': result['status'], 'cancel_requested': True}
    return {'run_id': run.name, 'status': result['status'], 'cancel_requested': False}


def output_tar(root, relative_paths, output):
    with tarfile.open(fileobj=output, mode='w|') as archive:
        for relative in sorted(relative_paths):
            source = checked_path(root, safe_relpath(relative))
            if not source.is_file():
                raise ValueError(f'归档文件不是普通文件: {relative}')
            archive.add(source, arcname=relative, recursive=False)


def export(request, output):
    config = config_for(request)
    with lock_project(config):
        source_map = source_manifest(config)
        if request.get('expected_digest') != digest(source_map):
            raise ValueError('远端源码已变化，请重新获取 manifest')
        output_tar(Path(config['remote_dir']), source_map, output)


def collect(request, output):
    config = config_for(request)
    run = run_path(config, request.get('run_id'))
    result = refresh_result(run)
    if result['status'] in {'queued', 'running'}:
        raise ValueError('任务仍在运行，完成后才能 collect')
    files = [name for name in ('result.json', 'request.json', 'source-manifest.json',
                              'task.log', 'worker.log') if (run / name).exists()]
    for artifact in result.get('artifacts', []):
        relative = safe_relpath(artifact['path'])
        if not relative.startswith('artifacts/'):
            raise ValueError('制品路径不合法')
        path = checked_path(run, relative)
        if path.stat().st_size != artifact['size'] or sha256(path) != artifact['sha256']:
            raise ValueError(f'制品在执行后发生变化: {relative}')
        files.append(relative)
    if (run / 'artifacts/sha256').is_file():
        files.append('artifacts/sha256')
    output_tar(run, files, output)


def doctor(request):
    config = config_for(request)
    policy = execution_policy(config)
    checks = {'home_separate_device': storage_is_separate(),
              'bwrap_available': bool(shutil.which('bwrap')) if policy['enabled'] else None,
              'source_exists': Path(config['remote_dir']).is_dir(),
              'home': str(HOME), 'remote_dir': config['remote_dir'],
              'python': sys.version.split()[0], 'sandbox': False,
              'temporary_directory': False, 'execution_policy': policy}
    checks['home_free_bytes'] = shutil.disk_usage(HOME).free
    if checks['home_separate_device']:
        if policy['enabled'] and not checks['bwrap_available']:
            checks['ok'] = False
            return checks
        with temporary('rkdev-doctor-') as temporary_name:
            probe = Path(temporary_name)
            if policy['enabled']:
                env = environment(config, probe)
                argv = sandbox_command(': > "$TMPDIR/probe" && : < /dev/null && test ! -S /run/docker.sock && '
                                       '! ( : > /tmp/rkdev-write-probe ) && '
                                       '! ( : > /dev/shm/rkdev-write-probe )', HOME, empty_mask(), env)
                result = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, env=launcher_environment(), timeout=15, check=False)
                checks['sandbox'] = result.returncode == 0 and (probe / 'probe').is_file()
                if not checks['sandbox']:
                    checks['sandbox_error'] = result.stderr.decode(errors='replace')[-2000:]
            else:
                (probe / 'probe').write_bytes(b'home temporary directory probe')
            checks['temporary_directory'] = (probe / 'probe').is_file()
    checks['ok'] = (checks['home_separate_device'] and checks['temporary_directory']
                    and (checks['sandbox'] if policy['enabled'] else True))
    return checks


def main(argv=None, input_stream=None, output_stream=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == '_worker':
        if len(argv) != 3:
            raise ValueError('worker 参数不合法')
        run = ensure_home(Path(argv[1]))
        lock_fd = int(argv[2])
        os.fstat(lock_fd)
        worker(run, lock_fd)
        return
    if len(argv) != 1:
        raise ValueError('用法: agent.py ACTION，stdin 第一行 JSON')
    input_stream = sys.stdin.buffer if input_stream is None else input_stream
    output_stream = sys.stdout.buffer if output_stream is None else output_stream
    line = input_stream.readline(MAX_REQUEST + 1)
    if len(line) > MAX_REQUEST or not line.endswith(b'\n'):
        raise ValueError('请求必须是小于 64 MiB 的单行 JSON')
    request = json.loads(line)
    if not isinstance(request, dict):
        raise ValueError('请求必须是对象')
    action = argv[0]
    if action == 'push':
        result = push(request, input_stream)
    elif action == 'manifest':
        config = config_for(request)
        with lock_project(config):
            source_map = source_manifest(config)
        result = {'manifest': source_map, 'digest': digest(source_map)}
    elif action in {'start', 'status', 'cancel', 'doctor'}:
        result = globals()[action](request)
    elif action == 'logs':
        config = config_for(request)
        path = run_path(config, request.get('run_id')) / 'task.log'
        ensure_home(path)
        with path.open('rb') as stream:
            shutil.copyfileobj(stream, output_stream)
        return
    elif action in {'collect', 'export'}:
        globals()[action](request, output_stream)
        return
    else:
        raise ValueError('未知 action: ' + action)
    output_stream.write((json.dumps(result, ensure_ascii=False, sort_keys=True) + '\n').encode())
    output_stream.flush()


if __name__ == '__main__':
    os.umask(0o077)
    try:
        main()
    except BaseException as error:
        print(json.dumps({'error': str(error), 'type': type(error).__name__}, ensure_ascii=False),
              file=sys.stderr)
        sys.exit(1)
