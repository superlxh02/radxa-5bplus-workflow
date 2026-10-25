#!/usr/bin/env python3
"""Revision-aware local driver for the ROCK 5B+ development agent."""
from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import types
import uuid

if os.environ.get("RKDEV_COMMON_B64"):
    _module = types.ModuleType("rkdev_common")
    _module.__file__ = "<embedded rkdev_common>"
    sys.modules["rkdev_common"] = _module
    exec(compile(base64.b64decode(os.environ["RKDEV_COMMON_B64"]), _module.__file__, "exec"), _module.__dict__)
import rkdev_common as common

MAX_REQUEST = 64 * 1024 * 1024


class ClientError(RuntimeError):
    pass


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n").encode()


def print_json(value):
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def ensure_dir(path):
    path = Path(path)
    if path.is_symlink():
        raise ClientError("拒绝符号链接目录：" + str(path))
    if path.exists():
        if not path.is_dir():
            raise ClientError("需要目录：" + str(path))
    else:
        ensure_dir(path.parent)
        path.mkdir(mode=0o700)
    return path


def atomic_json(path, value):
    if path.is_symlink():
        raise ClientError("拒绝符号链接：" + str(path))
    ensure_dir(path.parent)
    temporary = ensure_dir(path.parent / "tmp")
    descriptor, name = tempfile.mkstemp(prefix=".json-", dir=temporary)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(json_bytes(value))
            output.flush()
            os.fsync(output.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def init_config(args):
    path = Path(args.config).expanduser().absolute()
    if path.exists() or path.is_symlink():
        raise ClientError("配置已存在，未覆盖：" + str(path))
    name = args.name or path.parent.name
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
        raise ClientError("项目名只能包含字母、数字、下划线和连字符")
    templates = {
        "cpp": {"build": ["cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug", "cmake --build build --parallel 2"], "test": ["ctest --test-dir build --output-on-failure --no-tests=error"], "run": ["./build/app"]},
        "rust": {"build": ["cargo build"], "test": ["cargo test"], "run": ["cargo run"]},
        "custom": {"build": ["echo '请先配置 commands.build' >&2; exit 2"], "test": ["echo '请先配置 commands.test' >&2; exit 2"], "run": []},
    }
    config = {"version": 1, "name": name, "remote_dir": args.remote_dir or "/home/dev-lxh/workspace/" + name, "commands": templates[args.template], "artifacts": ["build/app"] if args.template == "cpp" else [], "timeout": 300, "env": {}, "exclude": [], "sandbox": getattr(args, 'sandbox', None) or 'auto', "intent": getattr(args, 'intent', None) or ''}
    config = common.validate_config(config)
    # O_EXCL also protects against another init racing this invocation.
    ensure_dir(path.parent)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(descriptor, "wb") as output:
        output.write(json_bytes(config))
    print("已创建 " + str(path) + "；请按项目修改 commands 和 artifacts。")


BOOTSTRAP = r'''
import base64, hashlib, json, os, pathlib, stat, sys
p=json.loads(sys.stdin.buffer.readline())
home=pathlib.Path.home()
if home != pathlib.Path('/home/dev-lxh'): raise SystemExit('开发 Agent 仅允许 dev-lxh home')
if home.is_symlink() or not home.is_dir() or home.stat().st_dev == pathlib.Path('/').stat().st_dev:
    raise SystemExit('开发目录必须位于独立挂载的 home 数据盘')
for part in [home, *home.parents]:
    if part.is_symlink(): raise SystemExit('拒绝 home 符号链接')
agent=base64.b64decode(p['agent'],validate=True); common=base64.b64decode(p['common'],validate=True)
version=hashlib.sha256(agent+bytes([0])+common).hexdigest()
if version != p['version']: raise SystemExit('Agent 摘要错误')
base=home
for part in ['.local','share','rkdev','agents',version]:
    base=base/part
    try: base.mkdir(mode=0o700)
    except FileExistsError: pass
    if base.is_symlink() or not base.is_dir(): raise SystemExit('拒绝 Agent 路径符号链接或非目录')
for name,data in [('agent.py',agent),('rkdev_common.py',common)]:
    target=base/name
    if target.is_symlink(): raise SystemExit('拒绝 Agent 文件符号链接')
    try:
        fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    except FileExistsError:
        if not target.is_file() or target.read_bytes()!=data: raise SystemExit('已有 Agent 内容不符')
    else:
        with os.fdopen(fd,'wb') as f: f.write(data)
print(json.dumps({'agent':str(base/'agent.py')}))
'''


def embedded_source(filename, env_name):
    value = os.environ.get(env_name)
    if value:
        return base64.b64decode(value, validate=True)
    return Path(__file__).with_name(filename).read_bytes()


def sync_plan(local, remote, baseline, initial=False):
    """Return remote changes to apply locally, rejecting three-way conflicts."""
    conflicts, writes, deletes = [], [], []
    for name in sorted(set(local) | set(remote) | set(baseline)):
        before, here, there = baseline.get(name), local.get(name), remote.get(name)
        if here != before and there != before and here != there:
            conflicts.append(name)
        elif there != before:
            if there is None:
                if here is not None:
                    deletes.append(name)
            elif here != there:
                writes.append(name)
    if conflicts:
        raise ClientError("源码存在双端冲突，未修改文件：" + ", ".join(conflicts[:20]))
    return writes, deletes


def extract_archive(archive, destination):
    """Extract regular files only, without tarfile's path or link semantics."""
    seen = set()
    ensure_dir(destination)
    with tarfile.open(archive, "r:*") as tar:
        for member in tar:
            rel = common.safe_relpath(member.name.rstrip("/") if member.isdir() else member.name)
            if rel in seen:
                raise ClientError("归档重复路径：" + rel)
            seen.add(rel)
            path = common.checked_path(destination, rel)
            if member.isdir():
                ensure_dir(path)
                continue
            if not member.isfile():
                raise ClientError("归档包含链接或特殊文件：" + rel)
            ensure_dir(path.parent)
            source = tar.extractfile(member)
            if source is None:
                raise ClientError("归档文件缺少内容：" + rel)
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with source, os.fdopen(descriptor, "wb") as output:
                shutil.copyfileobj(source, output, length=1024 * 1024)
            path.chmod(member.mode & 0o777)
    return seen


def file_sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_collected(root):
    result_path = common.checked_path(root, "result.json")
    if not result_path.is_file():
        raise ClientError("回传缺少 result.json")
    result = json.loads(result_path.read_text())
    listed = set()
    for artifact in result.get("artifacts", []):
        rel = common.safe_relpath(artifact["path"])
        if not rel.startswith("artifacts/") or rel in listed:
            raise ClientError("无效或重复的制品路径：" + rel)
        listed.add(rel)
        path = common.checked_path(root, rel)
        if not path.is_file() or path.stat().st_size != artifact["size"] or file_sha(path) != artifact["sha256"]:
            raise ClientError("制品完整性校验失败：" + rel)
    actual = {p.relative_to(root).as_posix() for p in (root / "artifacts").rglob("*") if p.is_file() and p != root / "artifacts/sha256"} if (root / "artifacts").exists() else set()
    if actual != listed:
        raise ClientError("制品清单与回传文件不一致")
    checksums = root / "artifacts/sha256"
    if checksums.exists():
        expected = "".join(item["sha256"] + "  " + item["path"][len("artifacts/"):] + "\n" for item in result.get("artifacts", []))
        if checksums.read_text() != expected:
            raise ClientError("制品 sha256 清单不一致")
    return result


class Client:
    def __init__(self, args):
        self.args = args
        self.config_path = Path(args.config).expanduser().absolute()
        if self.config_path.is_symlink():
            raise ClientError("拒绝配置符号链接")
        self.root = self.config_path.parent.resolve()
        self.config = common.validate_config(json.loads(self.config_path.read_text()))
        if getattr(args, 'sandbox', None) is not None:
            self.config['sandbox'] = args.sandbox
        if getattr(args, 'intent', None) is not None:
            self.config['intent'] = args.intent
        self.config = common.validate_config(self.config)
        self.workspace = ensure_dir(self.root / ".rkdev")
        self.tmp = ensure_dir(self.workspace / "tmp")
        self.agent = None

    def ssh(self):
        identity = str(Path(self.args.identity).expanduser())
        target = self.args.host
        if not re.fullmatch(r"[A-Za-z0-9_.:-]+", target) or target.startswith("-"):
            raise ClientError("无效 SSH 主机")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", self.args.user):
            raise ClientError("无效 SSH 用户")
        options = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3"]
        if target == "192.168.50.100":
            options.extend(["-o", "HostKeyAlias=rock5bplus.local"])
        return options + ["-p", str(self.args.port), "-l", self.args.user, "-i", identity, "--", target]

    def deploy(self):
        if self.agent:
            return
        agent = embedded_source("agent.py", "RKDEV_AGENT_B64")
        shared = embedded_source("rkdev_common.py", "RKDEV_COMMON_B64")
        payload = {"agent": base64.b64encode(agent).decode(), "common": base64.b64encode(shared).decode(), "version": hashlib.sha256(agent + b"\0" + shared).hexdigest()}
        proc = subprocess.run(self.ssh() + ["python3 -c " + shlex.quote(BOOTSTRAP)], input=json_bytes(payload), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if proc.returncode:
            raise ClientError("部署开发 Agent 失败：" + proc.stderr.decode(errors="replace").strip())
        try:
            self.agent = json.loads(proc.stdout)["agent"]
        except (ValueError, KeyError) as error:
            raise ClientError("Agent 部署响应无效") from error

    def call(self, action, payload=None, archive=None, output=None, raw=False):
        request = {"config": self.config, **(payload or {})}
        request_line = json_bytes(request)
        if len(request_line) > MAX_REQUEST:
            raise ClientError("请求 JSON 超过 64 MiB；请缩小源码范围或添加 exclude（当前 " + str(len(request_line)) + " 字节）")
        self.deploy()
        command = self.ssh() + ["python3 " + shlex.quote(self.agent) + " " + shlex.quote(action)]
        if archive:
            with tempfile.TemporaryFile(dir=self.tmp) as source:
                source.write(request_line)
                with Path(archive).open("rb") as incoming:
                    shutil.copyfileobj(incoming, source)
                source.seek(0)
                proc = subprocess.run(command, stdin=source, stdout=output if output else subprocess.PIPE, stderr=subprocess.PIPE)
        else:
            proc = subprocess.run(command, input=request_line, stdout=output if output else subprocess.PIPE, stderr=subprocess.PIPE)
        if proc.returncode:
            raise ClientError("远程 " + action + " 失败：" + proc.stderr.decode(errors="replace").strip())
        if output is not None or raw:
            return proc.stdout
        try:
            result = json.loads(proc.stdout)
        except ValueError as error:
            raise ClientError("远程 " + action + " 未返回有效 JSON") from error
        if isinstance(result, dict) and result.get("error") and "status" not in result:
            raise ClientError(str(result["error"]))
        return result

    def remote_identity(self):
        return {"host": self.args.host, "port": self.args.port, "user": self.args.user, "remote_dir": self.config["remote_dir"]}

    def baseline(self):
        state = self.workspace / "state.json"
        if state.is_symlink():
            raise ClientError("拒绝同步状态符号链接")
        if not state.exists():
            return None
        data = json.loads(state.read_text())
        if data.get("remote") != self.remote_identity():
            raise ClientError("同步状态属于其他远端；请使用独立项目目录")
        return data["baseline"]

    def save_baseline(self, manifest):
        atomic_json(self.workspace / "state.json", {"version": 1, "remote": self.remote_identity(), "baseline": manifest})

    def local_manifest(self):
        return common.manifest(self.root, self.config["exclude"])

    def remote_manifest(self):
        result = self.call("manifest")
        common.validate_manifest(result["manifest"])
        if result.get("digest") != common.digest(result["manifest"]):
            raise ClientError("远端源码清单摘要不符")
        return result

    @contextlib.contextmanager
    def lock(self):
        import fcntl
        path = self.workspace / "client.lock"
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(descriptor, "w") as output:
            try:
                fcntl.flock(output, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise ClientError("已有本地同步操作正在执行") from error
            yield

    def push(self):
        with self.lock():
            local = self.local_manifest()
            state = self.baseline()
            remote_result = self.remote_manifest()
            remote = remote_result["manifest"]
            if state is None:
                if remote and remote != local:
                    raise ClientError("远端已有不同源码；先 pull 合并，未覆盖远端")
            elif remote != state:
                raise ClientError("远端源码已改变；先 pull 合并，未覆盖远端")
            changed = sorted(name for name in local if local[name] != remote.get(name))
            deleted = sorted(set(remote) - set(local))
            with tempfile.TemporaryDirectory(prefix="push-", dir=self.tmp) as directory:
                archive = Path(directory) / "source.tar"
                with tarfile.open(archive, "w") as tar:
                    for name in changed:
                        path = common.checked_path(self.root, name)
                        if path.is_symlink() or not path.is_file():
                            raise ClientError("源码文件改变或包含链接：" + name)
                        tar.add(path, arcname=name, recursive=False)
                if self.local_manifest() != local:
                    raise ClientError("打包期间本地源码改变，请重试")
                response = self.call("push", {"expected_digest": remote_result["digest"], "manifest": local, "delete": deleted}, archive=archive)
            if response.get("manifest") != local or response.get("digest") != common.digest(local):
                raise ClientError("远端同步结果摘要不符，未更新本地基线")
            self.save_baseline(local)
            return {"ok": True, "uploaded": len(changed), "deleted": len(deleted), "digest": response["digest"]}

    def pull(self):
        with self.lock():
            local = self.local_manifest()
            baseline = self.baseline() or {}
            remote_result = self.remote_manifest()
            remote = remote_result["manifest"]
            writes, deletes = sync_plan(local, remote, baseline)
            with tempfile.TemporaryDirectory(prefix="pull-", dir=self.tmp) as directory:
                stage = Path(directory)
                archive = stage / "source.tar"
                with archive.open("wb") as output:
                    self.call("export", {"expected_digest": remote_result["digest"]}, output=output)
                extracted = stage / "source"
                extract_archive(archive, extracted)
                if common.manifest(extracted, []) != remote:
                    raise ClientError("下载源码摘要与远端快照不一致")
                if self.local_manifest() != local:
                    raise ClientError("下载期间本地源码改变，未写入，请重试")
                self.apply_pull(extracted, stage / "backup", local, remote, writes, deletes)
            self.save_baseline(remote)
            local_digest = common.digest(self.local_manifest())
            return {"ok": True, "downloaded": len(writes), "deleted": len(deletes), "digest": remote_result["digest"], "local_digest": local_digest, "matches_remote": local_digest == remote_result["digest"]}

    def apply_pull(self, extracted, backup, local, remote, writes, deletes):
        """Preflight and back up the complete change set, then roll back on error."""
        delete_set = set(deletes)
        directory_targets = []
        for name in writes:
            target = common.checked_path(self.root, name)
            if target.exists() and target.is_dir():
                # A tracked directory can become a file only when every child
                # file is already part of this deletion plan.
                for child in target.rglob("*"):
                    relative = child.relative_to(self.root).as_posix()
                    common.checked_path(self.root, relative)
                    if not child.is_dir() and (not child.is_file() or relative not in delete_set):
                        raise ClientError("本地目录含待保留文件，不能替换：" + relative)
                directory_targets.append(target)
            elif target.exists() and not target.is_file():
                raise ClientError("本地目标不是普通文件：" + name)
            ancestor = target.parent
            while ancestor != self.root:
                if ancestor.exists() and not ancestor.is_dir() and ancestor.relative_to(self.root).as_posix() not in delete_set:
                    raise ClientError("本地父路径不是目录：" + str(ancestor))
                ancestor = ancestor.parent
        originals = sorted(name for name in set(writes) | delete_set if name in local)
        ensure_dir(backup)
        for name in originals:
            path = common.checked_path(self.root, name)
            saved = common.checked_path(backup, name)
            ensure_dir(saved.parent)
            shutil.copy2(path, saved)
            if common.file_info(saved) != local[name]:
                raise ClientError("备份期间本地源码改变：" + name)
        if self.local_manifest() != local:
            raise ClientError("写入前本地源码改变，请重试")
        applied, removed, created, removed_dirs = [], [], [], []
        try:
            for name in deletes:
                target = common.checked_path(self.root, name)
                if common.file_info(target) != local[name]:
                    raise ClientError("写入期间本地源码改变：" + name)
                target.unlink()
                removed.append(name)
            for target in directory_targets:
                directories = [item for item in target.rglob("*") if item.is_dir()] + [target]
                for directory in sorted(directories, key=lambda item: len(item.parts), reverse=True):
                    directory.rmdir()
                    removed_dirs.append(directory)
            for name in writes:
                target = common.checked_path(self.root, name)
                if name in local and name not in delete_set:
                    if common.file_info(target) != local[name]:
                        raise ClientError("写入期间本地源码改变：" + name)
                elif target.exists():
                    raise ClientError("写入期间本地出现同名文件：" + name)
                missing = []
                parent = target.parent
                while not parent.exists():
                    missing.append(parent)
                    parent = parent.parent
                for parent in reversed(missing):
                    parent.mkdir(mode=0o700)
                    created.append(parent)
                os.replace(common.checked_path(extracted, name), target)
                applied.append(name)
        except BaseException as error:
            rollback_errors = []
            for name in reversed(applied):
                try:
                    target = common.checked_path(self.root, name)
                    if common.file_info(target) != remote[name]:
                        raise ClientError("回滚时文件已被外部修改：" + name)
                    target.unlink()
                except (OSError, ValueError, ClientError) as rollback_error:
                    rollback_errors.append(str(rollback_error))
            for directory in reversed(created):
                try:
                    directory.rmdir()
                except FileNotFoundError:
                    pass
                except OSError:
                    # An external file may have appeared; preserve it.
                    pass
            for directory in reversed(removed_dirs):
                try:
                    ensure_dir(directory)
                except (OSError, ClientError) as rollback_error:
                    rollback_errors.append(str(rollback_error))
            for name in originals:
                try:
                    target = common.checked_path(self.root, name)
                    if target.exists():
                        if target.is_file() and common.file_info(target) == local[name]:
                            continue
                        raise ClientError("回滚时保留外部修改：" + name)
                    ensure_dir(target.parent)
                    shutil.copy2(common.checked_path(backup, name), target)
                except (OSError, ValueError, ClientError) as rollback_error:
                    rollback_errors.append(str(rollback_error))
            if rollback_errors:
                recovery = ensure_dir(self.workspace / "recovery") / uuid.uuid4().hex
                os.replace(backup, recovery)
                raise ClientError("pull 中断，部分文件需要恢复；原文件备份：" + str(recovery) + "；" + "; ".join(rollback_errors)) from error
            raise

    def git_source(self):
        def git(*args):
            try:
                proc = subprocess.run(["git", "-C", str(self.root), *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            except FileNotFoundError:
                return None
            return proc.stdout.decode(errors="replace").strip() if proc.returncode == 0 else None
        repository = git("rev-parse", "--show-toplevel")
        if repository and Path(repository).resolve() == self.root:
            return {"commit": git("rev-parse", "HEAD"), "branch": git("branch", "--show-current"), "dirty": git("status", "--porcelain"), "local_digest": common.digest(self.local_manifest())}
        return {"commit": None, "branch": None, "dirty": None, "local_digest": common.digest(self.local_manifest())}

    def start(self, stages, expected_digest=None):
        if expected_digest is None:
            expected_digest = self.remote_manifest()["digest"]
        result = self.call("start", {"stages": stages, "source": self.git_source(), "expected_digest": expected_digest})
        run_id = result.get("run_id", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", run_id):
            raise ClientError("远端返回无效任务 ID")
        atomic_json(self.workspace / "latest.json", {"run_id": run_id})
        return result

    def run_id(self, value=None):
        if value:
            run_id = value
        else:
            latest = common.checked_path(self.workspace, "latest.json")
            if not latest.is_file():
                raise ClientError("请指定任务 ID，或先 start/cycle")
            run_id = json.loads(latest.read_text())["run_id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", run_id):
            raise ClientError("无效任务 ID")
        return run_id

    def wait(self, run_id):
        previous = None
        while True:
            result = self.call("status", {"run_id": run_id})
            status = result.get("status")
            if status != previous:
                print(run_id + ": " + str(status), file=sys.stderr)
                previous = status
            if status in {"succeeded", "success", "passed", "failed", "cancelled", "canceled", "interrupted", "error", "timeout"}:
                return result
            time.sleep(1)

    def collect(self, run_id):
        runs = ensure_dir(self.workspace / "runs")
        target = common.checked_path(runs, run_id)
        with tempfile.TemporaryDirectory(prefix="collect-", dir=self.tmp) as directory:
            stage = Path(directory)
            archive = stage / "result.tar"
            with archive.open("wb") as output:
                self.call("collect", {"run_id": run_id}, output=output)
            files = stage / "files"
            extract_archive(archive, files)
            result = verify_collected(files)
            if result.get("run_id") != run_id:
                raise ClientError("回传任务 ID 不符")
            if target.exists():
                if not target.is_dir():
                    raise ClientError("本地任务路径不是目录")
                # Never delete user files in a previously collected directory.
                existing = verify_collected(target)
                if existing != result:
                    raise ClientError("本地已有不同的任务结果，未覆盖：" + str(target))
            else:
                os.replace(files, target)
        return {"run_id": run_id, "status": result.get("status"), "directory": str(target), "artifacts": result.get("artifacts", [])}


def parser():
    result = argparse.ArgumentParser(description="安全同步源码并在 ROCK 5B+ 编译、测试、运行、回传")
    def connection(target, suppress=False):
        default = argparse.SUPPRESS if suppress else None
        target.add_argument("--config", default=default if suppress else ".rkdev.json")
        target.add_argument("--host", default=default if suppress else "rock5bplus")
        target.add_argument("--port", type=int, default=default if suppress else 22)
        target.add_argument("--user", default=default if suppress else "dev-lxh")
        target.add_argument("--identity", default=default if suppress else "~/.ssh/id_ed25519_rock5bplus")
        target.add_argument("--sandbox", choices=("auto", "on", "off"), default=default,
                            help="auto: 普通任务沙箱执行，性能分析/benchmark/对比任务直接执行")
        target.add_argument("--intent", default=default,
                            help="任务描述；auto 根据描述和执行命令选择是否使用沙箱")
    connection(result)
    commands = result.add_subparsers(dest="command", required=True)
    for name in ("init", "doctor", "push", "pull", "start", "cycle", "build", "test", "run", "status", "logs", "cancel", "wait", "collect"):
        command = commands.add_parser(name)
        connection(command, True)
        if name == "init":
            command.add_argument("--name")
            command.add_argument("--template", choices=("cpp", "rust", "custom"), default="custom")
            command.add_argument("--remote-dir")
        if name in ("cycle", "build", "test", "run"):
            command.add_argument("--mode", choices=("local", "remote"), default="local")
            command.add_argument("--detach", action="store_true")
        if name == "start":
            command.add_argument("--stages", default="build,test,run")
        if name in ("status", "logs", "cancel", "wait", "collect"):
            command.add_argument("run_id", nargs="?")
    return result


def successful(result):
    return result.get("status") in {"succeeded", "success", "passed"}


def main(argv=None):
    args = parser().parse_args(argv)
    active = None
    client = None
    try:
        if not 1 <= args.port <= 65535:
            raise ClientError("SSH 端口必须在 1–65535")
        if args.command == "init":
            init_config(args)
            return 0
        client = Client(args)
        if args.command == "doctor":
            result = client.call("doctor")
            print_json(result)
            return 0 if result.get("ok") else 1
        if args.command in ("push", "pull"):
            print_json(getattr(client, args.command)())
            return 0
        if args.command == "start":
            stages = args.stages.split(",")
            if not stages or any(stage not in {"build", "test", "run"} for stage in stages):
                raise ClientError("stages 只能是 build,test,run 的组合")
            print_json(client.start(stages))
            return 0
        if args.command in ("cycle", "build", "test", "run"):
            expected_digest = None
            if args.mode == "local":
                pushed = client.push()
                print_json(pushed)
                expected_digest = pushed["digest"]
            stages = ["build"] if args.command == "build" else ["build", "test"] if args.command == "test" else ["build", "test", "run"]
            started = client.start(stages, expected_digest=expected_digest)
            active = started["run_id"]
            print_json(started)
            if args.detach:
                return 0
            result = client.wait(active)
            # Collect evidence for failed tasks as well as successful tasks.
            print_json(client.collect(active))
            return 0 if successful(result) else 1
        active = client.run_id(args.run_id) if args.command != "status" or args.run_id else None
        if args.command == "logs":
            client.call("logs", {"run_id": active}, output=sys.stdout.buffer)
            return 0
        if args.command == "status":
            print_json(client.call("status", {"run_id": active} if active else {}))
            return 0
        if args.command == "cancel":
            print_json(client.call("cancel", {"run_id": active}))
            return 0
        if args.command == "wait":
            result = client.wait(active)
            print_json(result)
            return 0 if successful(result) else 1
        if args.command == "collect":
            print_json(client.collect(active))
            return 0
    except KeyboardInterrupt:
        print("\n本地等待已中断，远程任务继续运行。", file=sys.stderr)
        if active:
            print("查看：rk5b+_dev status " + active + "；取消：rk5b+_dev cancel " + active + "（使用相同 --config/连接参数）。", file=sys.stderr)
        return 130
    except (ClientError, OSError, ValueError, KeyError, tarfile.TarError) as error:
        print("rkdev: " + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
