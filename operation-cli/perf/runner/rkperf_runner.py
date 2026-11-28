#!/usr/bin/env python3
"""rkperf runner: a small JSON RPC daemon invoked over SSH.

Usage:
    rkperf_runner.py rpc          # one request on stdin, one response on stdout
    rkperf_runner.py worker ID    # internal detached worker

The runner never escalates privileges.  Its only privileged dependency is a
root-owned tcpdump copy with cap_net_raw, installed by panel/deploy/deploy.py.
"""

from __future__ import annotations

import base64
import fcntl
import json
import os
import signal
import subprocess
import sys
import time
import traceback
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import rkperf_tools  # noqa: E402
from rkperf_common import (  # noqa: E402
    JOBS,
    MAX_RESPONSE_BYTES,
    RPC_SCHEMA,
    RUNNER_VERSION,
    SCHEMA,
    STATE,
    append_event,
    artifact_path,
    atomic_json,
    cleanup_jobs,
    count_events,
    ensure_dirs,
    host_info,
    job_dir,
    list_artifacts,
    artifact_label,
    new_job_id,
    now_iso,
    process_list,
    read_events,
    read_json,
    safe_name,
)
from rkperf_schema import capabilities, normalize_request  # noqa: E402

LOCK_FILE = os.path.join(STATE, "runner.lock")
MAX_REQUEST_BYTES = 1 << 20


class RpcError(Exception):
    def __init__(self, message: str, code: str = "invalid"):
        super().__init__(message)
        self.code = code


def _job_meta_path(job: str) -> str:
    return os.path.join(job, "meta.json")


def _job_request_path(job: str) -> str:
    return os.path.join(job, "request.json")


def _job_summary_path(job: str) -> str:
    return os.path.join(job, "summary.json")


def _job_events_path(job: str) -> str:
    return os.path.join(job, "events.ndjson")


def _read_meta(job_id: str) -> Dict[str, Any]:
    job = job_dir(job_id)
    meta = read_json(_job_meta_path(job), None)
    if not isinstance(meta, dict):
        raise RpcError("任务不存在或元数据损坏", "not_found")
    return meta


def _write_meta(job: str, meta: Dict[str, Any]) -> None:
    atomic_json(_job_meta_path(job), meta)


def _active_jobs() -> List[Dict[str, Any]]:
    active: List[Dict[str, Any]] = []
    try:
        names = os.listdir(JOBS)
    except OSError:
        return active
    for name in names:
        try:
            meta = _read_meta(name)
        except (RpcError, ValueError):
            continue
        if meta.get("status") in ("queued", "running"):
            active.append(meta)
    active.sort(key=lambda item: item.get("createdAt", ""), reverse=True)
    return active


def _start(body: Dict[str, Any]) -> Dict[str, Any]:
    request = normalize_request(body)
    ensure_dirs()
    cleanup_jobs()
    if request["tool"] != "dmesg":
        running = [item for item in _active_jobs() if item.get("tool") != "dmesg"]
        if running:
            raise RpcError("已有性能任务在运行（%s）；同一时间只允许一个重任务，dmesg 可并发。" % running[0].get("jobId"), "busy")
    while True:
        job_id = new_job_id()
        job = job_dir(job_id)
        if not os.path.exists(job):
            break
    os.makedirs(job, mode=0o700)
    os.makedirs(os.path.join(job, "raw"), mode=0o700)
    meta = {
        "schema": SCHEMA,
        "jobId": job_id,
        "tool": request["tool"],
        "mode": request["mode"],
        "status": "queued",
        "createdAt": now_iso(),
        "startedAt": "",
        "finishedAt": "",
        "workerPid": 0,
        "headline": "任务已排队",
        "target": {
            "mode": request["mode"],
            "pid": request.get("pid") or None,
            "command": request.get("commandText") or "",
        },
        "options": request["options"],
    }
    atomic_json(_job_request_path(job), {"schema": SCHEMA, "runner": RUNNER_VERSION, "request": request})
    _write_meta(job, meta)
    append_event(_job_events_path(job), {"seq": 0, "t": 0, "type": "status", "message": "任务已创建，等待执行", "status": "queued"})
    log = open(os.path.join(job, "worker.log"), "ab", buffering=0)
    try:
        proc = subprocess.Popen(
            [sys.executable, os.path.realpath(__file__), "worker", job_id],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
            cwd=job,
            env=_worker_env(),
        )
    except OSError as err:
        log.close()
        meta.update({"status": "failed", "finishedAt": now_iso(), "headline": "无法启动执行器", "error": str(err)})
        _write_meta(job, meta)
        raise RpcError("无法启动执行器: %s" % err, "internal")
    finally:
        try:
            log.close()
        except OSError:
            pass
    meta["workerPid"] = proc.pid
    _write_meta(job, meta)
    return dict(meta)


def _worker_env() -> Dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = HERE + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _get(job_id: str) -> Dict[str, Any]:
    meta = _read_meta(job_id)
    job = job_dir(job_id)
    summary = read_json(_job_summary_path(job), None)
    return {"job": meta, "summary": summary}


def _list(limit: int = 50) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    try:
        names = os.listdir(JOBS)
    except OSError:
        names = []
    for name in names:
        try:
            meta = _read_meta(name)
        except (RpcError, ValueError):
            continue
        items.append(meta)
    items.sort(key=lambda item: item.get("createdAt", ""), reverse=True)
    return {"jobs": items[:max(1, min(200, int(limit)))]}


def _events(job_id: str, start: int = 0, limit: int = 5000) -> Dict[str, Any]:
    job = job_dir(job_id)
    _read_meta(job_id)
    items, total = read_events(_job_events_path(job), max(0, int(start)), max(1, min(5000, int(limit))))
    return {"events": items, "total": total, "next": start + len(items) if start + len(items) < total else None, "job": _read_meta(job_id)}


def _stop(job_id: str) -> Dict[str, Any]:
    meta = _read_meta(job_id)
    job = job_dir(job_id)
    if meta.get("status") not in ("queued", "running"):
        return {"ok": True, "job": meta, "message": "任务已经结束"}
    open(os.path.join(job, "stop"), "w", encoding="utf-8").write(now_iso())
    pid = int(meta.get("workerPid") or 0)
    if pid > 1:
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                os.kill(pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                pass
    meta["status"] = "cancelled"
    meta["finishedAt"] = now_iso()
    meta["headline"] = "任务已请求停止"
    _write_meta(job, meta)
    append_event(_job_events_path(job), {"seq": count_events(_job_events_path(job)), "t": 0, "type": "status", "message": "操作者请求停止任务", "status": "cancelled"})
    return {"ok": True, "job": meta}


def _delete(job_id: str) -> Dict[str, Any]:
    meta = _read_meta(job_id)
    if meta.get("status") in ("queued", "running"):
        raise RpcError("任务仍在运行，请先停止", "busy")
    job = job_dir(job_id)
    import shutil
    shutil.rmtree(job, ignore_errors=True)
    return {"ok": True}


def _artifact(job_id: str, name: str, offset: int = 0, limit: int = 1 << 20) -> Dict[str, Any]:
    job = job_dir(job_id)
    _read_meta(job_id)
    path = artifact_path(job, name)
    offset = max(0, int(offset))
    limit = max(1, min(2 << 20, int(limit)))
    size = os.path.getsize(path)
    with open(path, "rb") as handle:
        handle.seek(offset)
        data = handle.read(limit)
    return {
        "name": name,
        "offset": offset,
        "size": size,
        "next": offset + len(data) if offset + len(data) < size else None,
        "base64": base64.b64encode(data).decode("ascii"),
    }


def _wait_for_parent(job_id: str, meta: Dict[str, Any]) -> Dict[str, Any]:
    """Wait until the RPC parent has recorded our pid before writing status.

    The parent must write ``workerPid`` after Popen returns.  Without this
    handshake it can overwrite a ``running`` update written by this worker.
    """
    deadline = time.time() + 3.0
    while time.time() < deadline:
        current = read_json(_job_meta_path(job_dir(job_id)), None)
        if isinstance(current, dict) and int(current.get("workerPid") or 0) == os.getpid():
            return current
        time.sleep(0.02)
    return meta


def _start_worker(job_id: str) -> None:
    ensure_dirs()
    job = job_dir(job_id)
    payload = read_json(_job_request_path(job), None)
    request = payload.get("request") if isinstance(payload, dict) else None
    if not isinstance(request, dict):
        raise RuntimeError("任务请求不存在")
    meta = _wait_for_parent(job_id, _read_meta(job_id))
    if meta.get("status") == "cancelled" or os.path.exists(os.path.join(job, "stop")):
        meta["status"] = "cancelled"
        meta["finishedAt"] = now_iso()
        _write_meta(job, meta)
        return
    lock = open(LOCK_FILE, "a+")
    try:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if request["tool"] != "dmesg":
                raise RuntimeError("另一个性能任务正在运行；请稍后重试")
        meta.update({"status": "running", "startedAt": now_iso(), "headline": "正在执行 %s" % request["tool"]})
        meta["workerPid"] = os.getpid()
        _write_meta(job, meta)
        events_path = _job_events_path(job)
        seq = count_events(events_path)

        def progress(message: str, percent: int = 0) -> None:
            nonlocal seq
            seq += 1
            append_event(events_path, {"seq": seq, "t": percent, "type": "progress", "message": message, "percent": percent})
            meta["headline"] = message
            _write_meta(job, meta)

        rkperf_tools.CURRENT_STOP_FILE = os.path.join(job, "stop")
        summary = rkperf_tools.run_job(job, request, progress)
        cancelled = os.path.exists(os.path.join(job, "stop"))
        if cancelled:
            summary["status"] = "cancelled"
            summary["headline"] = "任务已停止：" + summary.get("headline", "")
        elif summary.get("exitCode") == 127:
            summary["status"] = "failed"
            summary["headline"] = "无法启动目标命令（exit 127）"
            summary.setdefault("findings", []).insert(0, {
                "severity": "critical", "confidence": "high", "title": "目标命令不存在",
                "detail": "工具返回 127；请检查启动命令的路径与参数。", "evidence": [request.get("commandText", "")],
                "suggestion": "先运行 `rkperf doctor`，确认命令在板端存在且可执行。",
            })
        else:
            summary["status"] = "succeeded"
        summary["jobId"] = job_id
        summary["finishedAt"] = now_iso()
        summary["durationMs"] = _duration_ms(meta.get("startedAt", ""), summary["finishedAt"])
        summary["artifacts"] = [dict(item, label=artifact_label(item["name"])) for item in list_artifacts(job)]
        atomic_json(_job_summary_path(job), summary)
        meta.update({
            "status": summary["status"],
            "finishedAt": summary["finishedAt"],
            "headline": summary.get("headline", ""),
            "durationMs": summary.get("durationMs", 0),
            "error": "" if summary["status"] == "succeeded" else summary.get("headline", ""),
        })
        _write_meta(job, meta)
        seq += 1
        append_event(events_path, {"seq": seq, "t": 100, "type": "status", "message": summary.get("headline", "任务完成"), "status": summary["status"]})
    except Exception as err:  # noqa: BLE001 - worker must always record a real failure
        meta = read_json(_job_meta_path(job), {}) or {}
        meta.update({"status": "failed", "finishedAt": now_iso(), "headline": "分析任务失败", "error": str(err)})
        _write_meta(job, meta)
        append_event(_job_events_path(job), {"seq": count_events(_job_events_path(job)), "t": 100, "type": "error", "message": str(err), "status": "failed"})
        try:
            with open(os.path.join(job, "worker.log"), "a", encoding="utf-8") as handle:
                handle.write(traceback.format_exc())
        except OSError:
            pass
    finally:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        lock.close()


def _artifact_label(name: str) -> str:
    labels = {
        "raw/strace.txt": "strace 原始输出",
        "raw/ltrace.txt": "ltrace 原始输出",
        "raw/capture.pcap": "网络抓包 pcap",
        "raw/perf.data": "perf 采样数据",
        "raw/perf-report.txt": "perf 热点报告",
        "raw/perf-script.txt": "perf 调用栈样本",
        "raw/dmesg.txt": "内核日志",
        "raw/gdb.txt": "gdb 现场输出",
    }
    return labels.get(name, name)


def _duration_ms(started: str, finished: str) -> int:
    try:
        import datetime as dt
        a = dt.datetime.fromisoformat(started)
        b = dt.datetime.fromisoformat(finished)
        return max(0, int((b - a).total_seconds() * 1000))
    except (TypeError, ValueError):
        return 0


def doctor() -> Dict[str, Any]:
    ensure_dirs()
    checks: List[Dict[str, Any]] = []
    tools = capabilities()
    for tool in tools["tools"]:
        checks.append({
            "id": tool["id"],
            "label": tool["shortName"],
            "ok": tool["available"],
            "detail": tool["version"] if tool["available"] else tool["reason"],
        })
    checks.append({"id": "state", "label": "状态目录", "ok": os.access(STATE, os.W_OK), "detail": STATE})
    checks.append({"id": "private-tcpdump", "label": "tcpdump cap 副本", "ok": os.path.isfile(os.path.join("/usr/local/libexec/rk5b-perf", "tcpdump")), "detail": "/usr/local/libexec/rk5b-perf/tcpdump"})
    return {
        "schema": "rkperf/doctor/v1",
        "runnerVersion": RUNNER_VERSION,
        "host": host_info(),
        "checks": checks,
        "tools": tools,
        "ok": all(item["ok"] for item in checks if item["id"] in ("strace", "ltrace", "perf-stat", "perf-record", "dmesg", "gdb", "state")),
    }


def dispatch(request: Dict[str, Any]) -> Dict[str, Any]:
    op = str(request.get("op") or "").strip()
    if op in ("ping", "version"):
        return {"schema": RPC_SCHEMA, "runnerVersion": RUNNER_VERSION, "host": host_info()}
    if op == "doctor":
        return doctor()
    if op == "schema" or op == "tools":
        return capabilities()
    if op == "ps":
        return {"processes": process_list(int(request.get("limit", 40)))}
    if op == "start":
        body = request.get("request")
        if not isinstance(body, dict):
            raise RpcError("start 需要 request 对象")
        return _start(body)
    if op == "status" or op == "get":
        return _get(str(request.get("jobId") or ""))
    if op == "list":
        return _list(int(request.get("limit", 50)))
    if op == "events":
        return _events(str(request.get("jobId") or ""), int(request.get("start", 0)), int(request.get("limit", 5000)))
    if op == "stop":
        return _stop(str(request.get("jobId") or ""))
    if op == "delete":
        return _delete(str(request.get("jobId") or ""))
    if op == "artifact":
        return _artifact(str(request.get("jobId") or ""), str(request.get("name") or ""), int(request.get("offset", 0)), int(request.get("limit", 1 << 20)))
    raise RpcError("未知操作: %s" % (op or "（空）"), "unknown_op")


def rpc_main() -> int:
    try:
        raw = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
    except OSError as err:
        print(json.dumps({"schema": RPC_SCHEMA, "ok": False, "error": "读取请求失败: %s" % err}, ensure_ascii=False))
        return 7
    if len(raw) > MAX_REQUEST_BYTES:
        print(json.dumps({"schema": RPC_SCHEMA, "ok": False, "error": "请求超过 1 MiB"}, ensure_ascii=False))
        return 2
    try:
        request = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as err:
        print(json.dumps({"schema": RPC_SCHEMA, "ok": False, "error": "请求不是有效 JSON: %s" % err}, ensure_ascii=False))
        return 2
    if not isinstance(request, dict):
        print(json.dumps({"schema": RPC_SCHEMA, "ok": False, "error": "请求必须是对象"}, ensure_ascii=False))
        return 2
    try:
        result = dispatch(request)
        response = {"schema": RPC_SCHEMA, "ok": True, "result": result}
        encoded = json.dumps(response, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > MAX_RESPONSE_BYTES:
            raise RpcError("响应超过 8 MiB；请分页读取", "too_large")
        sys.stdout.write(encoded + "\n")
        return 0
    except RpcError as err:
        print(json.dumps({"schema": RPC_SCHEMA, "ok": False, "error": str(err), "code": err.code}, ensure_ascii=False, separators=(",", ":")))
        return 2 if err.code in ("invalid", "unknown_op") else 4
    except (ValueError, RuntimeError) as err:
        print(json.dumps({"schema": RPC_SCHEMA, "ok": False, "error": str(err), "code": "invalid"}, ensure_ascii=False, separators=(",", ":")))
        return 2
    except Exception as err:  # noqa: BLE001
        print(json.dumps({"schema": RPC_SCHEMA, "ok": False, "error": "执行器内部错误: %s" % err, "code": "internal"}, ensure_ascii=False, separators=(",", ":")))
        return 7


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in ("rpc", "worker"):
        sys.stderr.write("usage: rkperf_runner.py rpc|worker JOB_ID\n")
        return 2
    if sys.argv[1] == "rpc":
        return rpc_main()
    if len(sys.argv) != 3:
        sys.stderr.write("usage: rkperf_runner.py worker JOB_ID\n")
        return 2
    _start_worker(sys.argv[2])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
