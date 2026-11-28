"""Shared constants and small helpers for the rkperf runner.

The runner deliberately uses only the Python standard library.  It executes on
the ROCK 5B+ as the normal dev-lxh user; no part of this module escalates
privileges.  tcpdump is the one exception and is invoked through a root-owned
copy that carries only cap_net_raw (installed by panel/deploy/deploy.py).
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SCHEMA = "rkperf/v1"
RPC_SCHEMA = "rkperf/rpc/v1"
RUNNER_VERSION = "1.0.0"

HOME = "/home/dev-lxh"
STATE = os.path.join(HOME, ".local", "state", "rkperf")
JOBS = os.path.join(STATE, "jobs")
TMP = os.path.join(HOME, "tmp")
MAX_DURATION = 1800
DEFAULT_DURATION = 10
MAX_RAW_BYTES = 64 * 1024 * 1024
MAX_EVENTS = 200_000
MAX_PCAP_BYTES = 512 * 1024 * 1024
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
RETENTION_DAYS = 7
RETENTION_JOBS = 50
RETENTION_BYTES = 2 * 1024 * 1024 * 1024
PRIVATE_TCPDUMP = "/usr/local/libexec/rk5b-perf/tcpdump"

TOOL_ORDER = ["strace", "ltrace", "perf-stat", "perf-record", "tcpdump", "dmesg", "gdb"]


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="milliseconds")


def monotonic_ms() -> int:
    return int(time.monotonic() * 1000)


def ensure_dirs() -> None:
    """Create state directories under home, never following a symlink."""
    for path in (STATE, JOBS, TMP):
        try:
            os.makedirs(path, mode=0o700, exist_ok=True)
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
                raise RuntimeError("状态目录被非目录或符号链接占用: %s" % path)
        except OSError as err:
            raise RuntimeError("无法创建状态目录 %s: %s" % (path, err))


def safe_name(value: str, fallback: str = "item") -> str:
    value = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value or "")).strip("-._")
    return (value or fallback)[:96]


def new_job_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.localtime()) + "-" + secrets.token_hex(3)


def job_dir(job_id: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", job_id or ""):
        raise ValueError("任务编号无效")
    path = os.path.realpath(os.path.join(JOBS, job_id))
    root = os.path.realpath(JOBS)
    if os.path.dirname(path) != root:
        raise ValueError("任务编号越界")
    return path


def clamp_int(value: Any, low: int, high: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def human_bytes(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "不可用"
    if number < 0:
        return "不可用"
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    index = 0
    while number >= 1024 and index < len(units) - 1:
        number /= 1024.0
        index += 1
    return ("%.0f %s" if index == 0 else "%.1f %s") % (number, units[index])


def atomic_json(path: str, value: Any) -> None:
    """Write JSON with a temporary file in the same directory and fsync."""
    directory = os.path.dirname(path)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def read_json(path: str, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def append_event(path: str, event: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    line = json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n"
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line)


def read_events(path: str, start: int = 0, limit: int = 5000) -> Tuple[List[Dict[str, Any]], int]:
    items: List[Dict[str, Any]] = []
    total = 0
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for total, line in enumerate(handle, 1):
                if total <= start:
                    continue
                if len(items) >= limit:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    items.append(event)
    except OSError:
        return [], 0
    return items, total


def count_events(path: str) -> int:
    total = 0
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for total, _ in enumerate(handle, 1):
                pass
    except OSError:
        return 0
    return total


def which(name: str) -> str:
    return shutil.which(name) or ""


def tool_version(path: str, args: Sequence[str]) -> str:
    if not path:
        return ""
    try:
        proc = subprocess.run(
            [path] + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=3,
            text=True,
            errors="replace",
        )
        line = (proc.stdout or "").strip().splitlines()
        return line[0][:180] if line else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def split_command(command: Any) -> List[str]:
    if isinstance(command, (list, tuple)):
        argv = [str(item) for item in command]
    else:
        text = str(command or "").strip()
        if not text:
            return []
        try:
            argv = shlex.split(text, posix=True)
        except ValueError as err:
            raise ValueError("启动命令的引号不匹配: %s" % err)
    if not argv:
        raise ValueError("请填写要启动的命令")
    if len(argv) > 64:
        raise ValueError("启动命令参数过多（最多 64 个）")
    for item in argv:
        if "\x00" in item:
            raise ValueError("启动命令包含非法字符")
        if len(item) > 4096:
            raise ValueError("单个命令参数过长")
    return argv


def proc_stat(pid: int) -> Optional[Dict[str, Any]]:
    """Return uid, state, comm, starttime and rss for a live process."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if pid <= 1:
        return None
    try:
        with open("/proc/%d/stat" % pid, "r", encoding="utf-8", errors="replace") as handle:
            raw = handle.read()
    except OSError:
        return None
    close = raw.rfind(")")
    if close < 0:
        return None
    comm = raw[raw.find("(") + 1:close]
    rest = raw[close + 2:].split()
    if len(rest) < 20:
        return None
    try:
        uid = os.stat("/proc/%d" % pid).st_uid
    except OSError:
        return None
    return {
        "pid": pid,
        "comm": comm,
        "state": rest[0],
        "uid": uid,
        "starttime": rest[19],
        "rssPages": _int(rest[21]) if len(rest) > 21 else 0,
    }


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def pid_owner(pid: int) -> Optional[int]:
    try:
        return os.stat("/proc/%d" % int(pid)).st_uid
    except (OSError, ValueError):
        return None


def validate_pid(pid: Any, require_self: bool = True) -> Tuple[int, str]:
    info = proc_stat(pid)
    if not info:
        raise ValueError("进程 %s 不存在或已经退出" % pid)
    if info["state"] == "Z":
        raise ValueError("进程 %s 已是僵尸进程" % info["pid"])
    if require_self and info["uid"] != os.getuid():
        raise ValueError("只能分析当前用户 own 的进程（目标 uid=%s）" % info["uid"])
    return info["pid"], info["starttime"]


def pid_is_same(pid: int, starttime: str) -> bool:
    info = proc_stat(pid)
    return bool(info and info["starttime"] == str(starttime))


def process_list(limit: int = 40) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    uid = os.getuid()
    try:
        names = os.listdir("/proc")
    except OSError:
        return items
    for name in names:
        if not name.isdigit():
            continue
        info = proc_stat(int(name))
        if not info or info["uid"] != uid or info["state"] == "Z":
            continue
        try:
            with open("/proc/%d/cmdline" % info["pid"], "rb") as handle:
                raw = handle.read(4096)
            cmdline = " ".join(part.decode("utf-8", "replace") for part in raw.split(b"\x00") if part)
        except OSError:
            cmdline = ""
        try:
            with open("/proc/%d/status" % info["pid"], "r", encoding="utf-8", errors="replace") as handle:
                status = handle.read(8192)
            threads = _int(re.search(r"^Threads:\s*(\d+)", status, re.M).group(1)) if re.search(r"^Threads:\s*(\d+)", status, re.M) else 1
        except (OSError, AttributeError):
            threads = 1
        items.append({
            "pid": info["pid"],
            "name": info["comm"],
            "command": cmdline[:300],
            "state": info["state"],
            "threads": threads,
            "rss": info["rssPages"] * (os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else 4096),
        })
    items.sort(key=lambda item: (item["rss"], item["pid"]), reverse=True)
    return items[:max(1, min(200, int(limit)))]


def loadavg() -> List[float]:
    try:
        with open("/proc/loadavg", "r", encoding="utf-8") as handle:
            return [float(value) for value in handle.read().split()[:3]]
    except (OSError, ValueError):
        return []


def host_info() -> Dict[str, Any]:
    uname = os.uname()
    try:
        with open("/etc/os-release", "r", encoding="utf-8") as handle:
            os_name = ""
            for line in handle:
                if line.startswith("PRETTY_NAME="):
                    os_name = line.split("=", 1)[1].strip().strip('"')
                    break
    except OSError:
        os_name = ""
    return {
        "hostname": uname.nodename,
        "kernel": uname.release,
        "arch": uname.machine,
        "os": os_name,
        "python": sys.version.split()[0],
        "uid": os.getuid(),
        "user": os.environ.get("USER", "dev-lxh"),
        "load": loadavg(),
    }


def find_interfaces() -> List[str]:
    found = ["any"]
    try:
        for name in sorted(os.listdir("/sys/class/net")):
            if re.fullmatch(r"[A-Za-z0-9_.:-]{1,32}", name) and name not in found:
                found.append(name)
    except OSError:
        pass
    return found


def summarize_bytes(paths: Iterable[str]) -> int:
    total = 0
    for path in paths:
        try:
            total += os.path.getsize(path)
        except OSError:
            pass
    return total


def tail_text(path: str, limit: int = 200_000) -> str:
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as handle:
            if size > limit:
                handle.seek(-limit, os.SEEK_END)
            data = handle.read()
        return data.decode("utf-8", "replace")
    except OSError:
        return ""


ARTIFACT_LABELS = {
    "raw/strace.txt": "strace 原始输出",
    "raw/ltrace.txt": "ltrace 原始输出",
    "raw/perf.data": "perf 采样数据",
    "raw/perf-stat.stderr.txt": "perf stat 原始输出",
    "raw/perf-stat-retry.stderr.txt": "perf stat 兜底输出",
    "raw/perf-report.txt": "perf 热点报告",
    "raw/perf-script.txt": "perf 调用栈",
    "raw/tcpdump.pcap": "网络抓包",
    "raw/dmesg.txt": "内核日志",
    "raw/gdb.txt": "gdb 栈与寄存器",
}


def artifact_label(rel: str) -> str:
    if rel in ARTIFACT_LABELS:
        return ARTIFACT_LABELS[rel]
    if rel.startswith("raw/"):
        return "原始证据"
    return ""


def list_artifacts(job: str) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    for base, _dirs, files in os.walk(job):
        for name in files:
            path = os.path.join(base, name)
            rel = os.path.relpath(path, job)
            if rel in ("request.json", "meta.json", "summary.json", "events.ndjson", "worker.log"):
                continue
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            if size <= 0:
                continue
            mime = "application/octet-stream"
            if rel.endswith((".txt", ".log", ".json", ".ndjson")):
                mime = "text/plain; charset=utf-8"
            elif rel.endswith(".pcap"):
                mime = "application/vnd.tcpdump.pcap"
            elif rel.endswith(".data"):
                mime = "application/octet-stream"
            result.append({
                "name": rel,
                "size": size,
                "mime": mime,
                "text": mime.startswith("text/"),
                "label": artifact_label(rel),
            })
    result.sort(key=lambda item: item["name"])
    return result


def artifact_path(job: str, name: str) -> str:
    if not name or "\x00" in name or name.startswith("/") or ".." in name.split("/"):
        raise ValueError("附件名称无效")
    path = os.path.realpath(os.path.join(job, name))
    root = os.path.realpath(job)
    if not path.startswith(root + os.sep):
        raise ValueError("附件路径越界")
    if not os.path.isfile(path):
        raise ValueError("附件不存在")
    return path


def mime_for(path: str) -> str:
    if path.endswith((".txt", ".log", ".json", ".ndjson")):
        return "text/plain; charset=utf-8"
    if path.endswith(".pcap"):
        return "application/vnd.tcpdump.pcap"
    return "application/octet-stream"


def cleanup_jobs() -> None:
    """Keep the newest jobs within count/age/size limits."""
    try:
        candidates = []
        for name in os.listdir(JOBS):
            path = os.path.join(JOBS, name)
            if not os.path.isdir(path) or os.path.islink(path):
                continue
            try:
                candidates.append((os.path.getmtime(path), path))
            except OSError:
                continue
        candidates.sort(reverse=True)
        cutoff = time.time() - RETENTION_DAYS * 86400
        total = 0
        for index, (mtime, path) in enumerate(candidates):
            size = summarize_bytes(
                os.path.join(base, name)
                for base, _dirs, files in os.walk(path)
                for name in files
            )
            if index >= RETENTION_JOBS or mtime < cutoff or total + size > RETENTION_BYTES:
                shutil.rmtree(path, ignore_errors=True)
            else:
                total += size
    except OSError:
        pass


def json_loads_line(line: str) -> Optional[Dict[str, Any]]:
    try:
        value = json.loads(line)
        return value if isinstance(value, dict) else None
    except ValueError:
        return None
