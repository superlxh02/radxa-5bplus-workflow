"""Shared, dependency-free validation and source fingerprints for rk5b+_dev."""
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import stat

BOARD_HOME = Path('/home/dev-lxh')
BOARD_TMP = BOARD_HOME / 'tmp'
DEFAULT_EXCLUDE = [
    '.git', '.rkdev', '.secrets', '.private', 'backup', 'build', 'build-*',
    'cmake-build-*', 'target', 'node_modules', '__pycache__', '*.pyc', '.cache',
    '.venv', 'venv', '.DS_Store', 'vcpkg_installed',
]
RESERVED_ENV = {
    'HOME', 'TMPDIR', 'TMP', 'TEMP', 'GOTMPDIR', 'XDG_CACHE_HOME',
    'XDG_RUNTIME_DIR', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'GOCACHE',
    'PIP_CACHE_DIR', 'npm_config_cache', 'BASH_ENV', 'ENV', 'LD_PRELOAD',
}


def safe_relpath(value):
    if not isinstance(value, str) or not value or '\\' in value:
        raise ValueError('invalid relative path: %r' % value)
    if any(ord(c) < 32 for c in value) or value.startswith('/'):
        raise ValueError('absolute/control-character path is forbidden: %r' % value)
    if any(part in ('', '.', '..') for part in value.split('/')):
        raise ValueError('path traversal is forbidden: %r' % value)
    return value


def checked_path(root, relative):
    relative = safe_relpath(relative)
    root = Path(root)
    if root.is_symlink():
        raise ValueError('symlink root is forbidden: %s' % root)
    current = root
    for part in relative.split('/'):
        current = current / part
        if current.is_symlink():
            raise ValueError('symlink path is forbidden: %s' % current)
    return current


def ensure_home(value, allow_home=False):
    p = Path(value)
    if not p.is_absolute() or '..' in p.parts or any(ord(c) < 32 for c in str(p)):
        raise ValueError('board path must be absolute and within /home/dev-lxh')
    try:
        rel = p.relative_to(BOARD_HOME)
    except ValueError:
        raise ValueError('board writes outside /home/dev-lxh are forbidden: %s' % p)
    if not rel.parts and not allow_home:
        raise ValueError('the whole home directory cannot be a project target')
    if BOARD_HOME.is_symlink():
        raise ValueError('board home must not be a symlink')
    current = BOARD_HOME
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError('board path traverses a symlink: %s' % current)
    return p


def validate_config(raw):
    if not isinstance(raw, dict):
        raise ValueError('configuration must be a JSON object')
    unknown = set(raw) - {'version', 'name', 'remote_dir', 'commands', 'artifacts', 'timeout', 'env', 'exclude', 'sandbox', 'intent'}
    if unknown:
        raise ValueError('unknown configuration fields: ' + ', '.join(sorted(unknown)))
    if type(raw.get('version', 1)) is not int or raw.get('version', 1) != 1:
        raise ValueError('configuration version must be 1')
    name = raw.get('name')
    if not isinstance(name, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}', name):
        raise ValueError('name must contain 1..64 letters, digits, _ or -')
    remote_dir = str(raw.get('remote_dir', BOARD_HOME / 'workspace' / name))
    # Lexical validation also runs on macOS; physical checks run on the board.
    p = Path(remote_dir)
    if not p.is_absolute() or '..' in p.parts or str(p) != remote_dir:
        raise ValueError('remote_dir must be a normalized absolute path')
    try:
        rel = p.relative_to(BOARD_HOME)
    except ValueError:
        raise ValueError('remote_dir must be within /home/dev-lxh')
    if not rel.parts or rel.parts[0] in ('.local', '.ssh', '.cache', '.config'):
        raise ValueError('remote_dir must be a dedicated project directory under home')
    if len(rel.parts) == 1 and rel.parts[0] in ('workspace', 'Projects', 'tmp'):
        raise ValueError('remote_dir must name a project, not the workspace parent')
    if any(ord(c) < 32 for c in remote_dir) or '\\' in remote_dir:
        raise ValueError('invalid remote_dir')
    commands = raw.get('commands')
    if not isinstance(commands, dict) or set(commands) - {'build', 'test', 'run'}:
        raise ValueError('commands must contain build/test/run arrays')
    normalized = {}
    for stage in ('build', 'test', 'run'):
        values = commands.get(stage, [])
        if isinstance(values, str):
            values = [values]
        if not isinstance(values, list) or any(not isinstance(v, str) or not v.strip() or '\x00' in v for v in values):
            raise ValueError('commands.%s must contain shell command strings' % stage)
        if stage in ('build', 'test') and not values:
            raise ValueError('commands.%s must specify an actual command' % stage)
        normalized[stage] = values
    timeout = raw.get('timeout', 300)
    if type(timeout) is not int or not 1 <= timeout <= 86400:
        raise ValueError('timeout must be an integer in 1..86400 seconds')
    sandbox = raw.get('sandbox', 'auto')
    if sandbox not in ('auto', 'on', 'off'):
        raise ValueError('sandbox must be auto, on or off')
    intent = raw.get('intent', '')
    if not isinstance(intent, str) or '\x00' in intent:
        raise ValueError('intent must be a task description string')
    artifacts = raw.get('artifacts', [])
    if not isinstance(artifacts, list):
        raise ValueError('artifacts must be relative path/glob strings')
    for item in artifacts:
        safe_relpath(item)
    excludes = raw.get('exclude', [])
    if not isinstance(excludes, list) or any(not isinstance(x, str) or not x or '\x00' in x for x in excludes):
        raise ValueError('exclude must be a string array')
    env = raw.get('env', {})
    if not isinstance(env, dict):
        raise ValueError('env must be an object')
    for key, value in env.items():
        if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key):
            raise ValueError('invalid environment variable name')
        if key in RESERVED_ENV or not isinstance(value, str) or '\x00' in value:
            raise ValueError('reserved or invalid environment variable: %s' % key)
    return {'version': 1, 'name': name, 'remote_dir': remote_dir,
            'commands': normalized, 'artifacts': artifacts, 'timeout': timeout,
            'sandbox': sandbox, 'intent': intent,
            'env': env, 'exclude': list(dict.fromkeys(DEFAULT_EXCLUDE + excludes))}


def execution_policy(config):
    """Explicit selection wins; performance task keywords opt auto out of bwrap."""
    requested = config.get('sandbox', 'auto')
    if requested not in ('auto', 'on', 'off'):
        raise ValueError('sandbox must be auto, on or off')
    description = '\n'.join([config.get('intent', '')] + [
        command for stage in ('build', 'test', 'run')
        for command in config['commands'].get(stage, [])]).casefold()
    keywords = ('性能分析', '性能测试', '基准测试', '对比',
                'benchmark', 'profiling', 'performance', 'compare')
    matches = [word for word in keywords if word in description]
    enabled = requested == 'on' or (requested == 'auto' and not matches)
    reason = ('explicit_' + requested if requested != 'auto' else
              'keyword_match' if matches else 'default_sandbox')
    return {'requested': requested, 'enabled': enabled, 'reason': reason,
            'matched_keywords': matches}


def excluded(relative, patterns):
    return any(fnmatch.fnmatchcase(relative, pattern) or
               any(fnmatch.fnmatchcase(part, pattern) for part in relative.split('/'))
               for pattern in patterns)


def file_info(path):
    path = Path(path)
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode):
        raise ValueError('only ordinary source files are supported: %s' % path)
    h = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            h.update(chunk)
    after = path.lstat()
    if (st.st_ino, st.st_size, st.st_mtime_ns, st.st_mode) != (after.st_ino, after.st_size, after.st_mtime_ns, after.st_mode):
        raise ValueError('file changed while fingerprinting: %s' % path)
    return {'sha256': h.hexdigest(), 'size': st.st_size, 'mode': stat.S_IMODE(st.st_mode) & 0o777}


def manifest(root, exclude=()):
    root = Path(root)
    if root.is_symlink():
        raise ValueError('source root must not be a symlink')
    if not root.exists():
        return {}
    if not root.is_dir():
        raise ValueError('source root must be a directory')
    result = {}
    def visit(directory, prefix=''):
        for entry in sorted(os.scandir(directory), key=lambda e: e.name):
            rel = prefix + entry.name
            if excluded(rel, exclude):
                continue
            safe_relpath(rel)
            if entry.is_symlink():
                raise ValueError('source symlinks are not supported: %s' % rel)
            if entry.is_dir(follow_symlinks=False):
                visit(Path(entry.path), rel + '/')
            else:
                result[rel] = file_info(entry.path)
            if len(result) > 100000:
                raise ValueError('source exceeds 100000 files; narrow source/exclude')
    visit(root)
    return result


def validate_manifest(value):
    if not isinstance(value, dict) or len(value) > 100000:
        raise ValueError('invalid source manifest')
    for rel, info in value.items():
        safe_relpath(rel)
        if not isinstance(info, dict) or set(info) != {'sha256', 'size', 'mode'}:
            raise ValueError('invalid file metadata: %s' % rel)
        if not isinstance(info['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', info['sha256']):
            raise ValueError('invalid source checksum')
        if type(info['size']) is not int or info['size'] < 0 or type(info['mode']) is not int or not 0 <= info['mode'] <= 0o777:
            raise ValueError('invalid source size/mode')
    return value


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()).hexdigest()
