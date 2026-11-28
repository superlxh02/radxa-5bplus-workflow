"""Tool execution and human-readable result builders for rkperf.

Every public result follows one shape:

    schema / jobId / tool / mode / target / status / headline / metrics /
    findings / timeline / tables / artifacts / nextCommands

The parsers are intentionally rule based: no model, no network, deterministic
Chinese explanations.  Raw evidence stays in the job directory.
"""

from __future__ import annotations

import collections
import json
import os
import re
import signal
import subprocess
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from rkperf_common import (
    MAX_EVENTS,
    PRIVATE_TCPDUMP,
    artifact_path,
    atomic_json,
    clamp_int,
    human_bytes,
    list_artifacts,
    now_iso,
    pid_is_same,
    proc_stat,
    which,
)
from rkperf_schema import TOOL_BY_ID, normalize_request

SEVERITY_ORDER = {"critical": 0, "high": 1, "warning": 2, "info": 3, "good": 4}
CURRENT_STOP_FILE: Optional[str] = None


def _finding(severity: str, confidence: str, title: str, detail: str, evidence: Sequence[str], suggestion: str) -> Dict[str, Any]:
    return {
        "severity": severity,
        "confidence": confidence,
        "title": title,
        "detail": detail,
        "evidence": list(evidence)[:6],
        "suggestion": suggestion,
    }


def _metric(label: str, value: Any, unit: str = "", help_text: str = "", raw: Any = None) -> Dict[str, Any]:
    return {"label": label, "value": value, "unit": unit, "help": help_text, "raw": raw if raw is not None else value}


def _result(request: Dict[str, Any], job_id: str, headline: str, metrics: List[Dict[str, Any]], findings: List[Dict[str, Any]], timeline: List[Dict[str, Any]], tables: Optional[Dict[str, Any]] = None, next_commands: Optional[List[str]] = None) -> Dict[str, Any]:
    target: Dict[str, Any] = {"mode": request["mode"]}
    if request.get("pid"):
        target["pid"] = request["pid"]
        info = proc_stat(request["pid"])
        if info:
            target["name"] = info["comm"]
    if request.get("commandText"):
        target["command"] = request["commandText"]
    return {
        "schema": "rkperf/v1",
        "jobId": job_id,
        "tool": request["tool"],
        "toolName": TOOL_BY_ID[request["tool"]]["name"],
        "mode": request["mode"],
        "target": target,
        "headline": headline,
        "metrics": metrics,
        "findings": sorted(findings, key=lambda item: SEVERITY_ORDER.get(item["severity"], 9)),
        "timeline": timeline[:600],
        "tables": tables or {},
        "nextCommands": next_commands or [],
    }


def _timeline(events: List[Dict[str, Any]], max_items: int = 500) -> List[Dict[str, Any]]:
    if len(events) <= max_items:
        return events
    # Keep the shape readable: evenly sample, but always retain errors/slow.
    priority = [event for event in events if event.get("kind") in ("error", "critical", "slow", "signal")]
    rest = [event for event in events if event not in priority]
    budget = max(10, max_items - min(len(priority), max_items // 2))
    step = max(1, len(rest) // max(1, budget))
    sampled = rest[::step][:budget]
    combined = priority[:max_items // 2] + sampled
    combined.sort(key=lambda item: item.get("t", 0))
    return combined[:max_items]


def _run_timed(argv: Sequence[str], duration: int, stdout_path: str, stderr_path: str, cwd: str) -> Dict[str, Any]:
    """Run a process group for at most duration seconds.

    A stop signal is expected for sampling tools; callers decide whether that
    is an error.  SIGINT first gives perf/tcpdump/strace a chance to flush.
    """
    os.makedirs(os.path.dirname(stdout_path), mode=0o700, exist_ok=True)
    out = open(stdout_path, "wb")
    err = open(stderr_path, "wb")
    started = time.monotonic()
    proc: Optional[subprocess.Popen] = None
    stopped = False
    try:
        proc = subprocess.Popen(
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            cwd=cwd,
            start_new_session=True,
            env=_env(),
        )
        deadline = started + max(1, duration)
        while proc.poll() is None:
            if CURRENT_STOP_FILE and os.path.exists(CURRENT_STOP_FILE):
                stopped = True
                _signal_group(proc, signal.SIGINT)
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    _signal_group(proc, signal.SIGKILL)
                    proc.wait(timeout=2)
                break
            if time.monotonic() >= deadline:
                stopped = True
                _signal_group(proc, signal.SIGINT)
                try:
                    proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    _signal_group(proc, signal.SIGTERM)
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        _signal_group(proc, signal.SIGKILL)
                        proc.wait(timeout=2)
                break
            time.sleep(0.05)
        code = proc.returncode
    except FileNotFoundError:
        code = 127
    except OSError as err_obj:
        code = 126
        err.write(str(err_obj).encode("utf-8", "replace"))
    finally:
        try:
            out.close()
        except OSError:
            pass
        try:
            err.close()
        except OSError:
            pass
    return {
        "argv": list(argv),
        "exitCode": code,
        "stoppedByLimit": stopped,
        "elapsedMs": int((time.monotonic() - started) * 1000),
    }


def _env() -> Dict[str, str]:
    env = dict(os.environ)
    env.setdefault("LC_ALL", "C.UTF-8")
    env["PERF_SUPPRESS_COLOR"] = "1"
    return env


def _signal_group(proc: subprocess.Popen, sig: int) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), sig)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.send_signal(sig)
        except (ProcessLookupError, OSError):
            pass


def _tail(path: str, limit: int = 120_000) -> str:
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as handle:
            if size > limit:
                handle.seek(-limit, os.SEEK_END)
            return handle.read().decode("utf-8", "replace")
    except OSError:
        return ""


def _write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def _base(job: str, name: str) -> str:
    return os.path.join(job, "raw", name)


def _progress(callback, message: str, percent: int = 0) -> None:
    if callback:
        callback(message, percent)


def run_job(job: str, request: Dict[str, Any], progress=None) -> Dict[str, Any]:
    tool = request["tool"]
    if tool == "strace":
        return _run_strace(job, request, progress)
    if tool == "ltrace":
        return _run_ltrace(job, request, progress)
    if tool == "perf-stat":
        return _run_perf_stat(job, request, progress)
    if tool == "perf-record":
        return _run_perf_record(job, request, progress)
    if tool == "tcpdump":
        return _run_tcpdump(job, request, progress)
    if tool == "dmesg":
        return _run_dmesg(job, request, progress)
    if tool == "gdb":
        return _run_gdb(job, request, progress)
    raise ValueError("未知工具: %s" % tool)


def _target_alive(request: Dict[str, Any]) -> None:
    if request["mode"] == "attach" and not pid_is_same(request["pid"], request.get("pidStart", "")):
        raise RuntimeError("目标进程已经退出或被复用了 PID")


def _strace_trace_expr(value: str) -> str:
    mapping = {
        "network": "%network",
        "file": "%file",
        "process": "%process",
        "memory": "%memory",
        "ipc": "%ipc",
        "signal": "%signal",
    }
    return mapping.get(value, "")


def _run_strace(job: str, request: Dict[str, Any], progress) -> Dict[str, Any]:
    _target_alive(request)
    _progress(progress, "正在启动 strace 并等待目标产生系统调用……", 15)
    raw = _base(job, "strace.txt")
    err = _base(job, "strace.stderr.txt")
    options = request["options"]
    argv = [which("strace") or "strace", "-f", "-tt", "-T", "-s", str(clamp_int(options.get("stringLen"), 32, 4096, 256)), "-o", raw]
    expr = _strace_trace_expr(str(options.get("syscalls") or "all"))
    if expr:
        argv += ["-e", "trace=" + expr]
    if request["mode"] == "attach":
        argv += ["-p", str(request["pid"])]
    else:
        argv += ["--"] + list(request["command"])
    run = _run_timed(argv, int(options.get("duration", 10)), _base(job, "strace.stdout.txt"), err, job)
    return _parse_strace(job, request, run, raw, err)


_STRACE_RE = re.compile(
    r"^\s*(?:(\d+)\s+)?(\d{2}:\d{2}:\d{2}\.\d+)\s+([A-Za-z0-9_]+)\((.*)\)\s+=\s+(-?\d+(?:\s+[A-Z][A-Z0-9]+)?|\?)(?:\s+<([\d.]+)>)?"
)
_STRACE_EVENT_RE = re.compile(r"^(?:\[pid\s+(\d+)\]\s+)?(?:(\d+)\s+)?([A-Za-z0-9_]+)\(")


def _bucket_calls(events: List[Dict[str, Any]], bucket_ms: int = 100, lane: str = "系统调用") -> List[Dict[str, Any]]:
    """Turn a dense call stream into one bar per time bucket."""
    if len(events) <= 80:
        return events
    buckets: Dict[int, Dict[str, Any]] = {}
    for event in events:
        start = int(event.get("t", 0)) // bucket_ms * bucket_ms
        item = buckets.setdefault(start, {"count": 0, "errors": 0, "slow": 0, "max": 0.0})
        item["count"] += 1
        if event.get("kind") == "error":
            item["errors"] += 1
        elif event.get("kind") == "slow":
            item["slow"] += 1
        item["max"] = max(item["max"], float(event.get("dur", 0)))
    out = []
    for start in sorted(buckets):
        item = buckets[start]
        parts = ["%d 次调用" % item["count"]]
        if item["errors"]:
            parts.append("%d 次错误" % item["errors"])
        if item["slow"]:
            parts.append("%d 次慢调用" % item["slow"])
        out.append({
            "t": start,
            "lane": lane,
            "label": "，".join(parts),
            "kind": "error" if item["errors"] else ("slow" if item["slow"] else "ok"),
            "dur": bucket_ms,
            "detail": "该时间桶内最慢调用 %.1f ms" % item["max"],
        })
    return out


def _parse_strace(job: str, request: Dict[str, Any], run: Dict[str, Any], raw: str, err: str) -> Dict[str, Any]:
    lines = _tail(raw, 8_000_000).splitlines()
    counts: collections.Counter = collections.Counter()
    errors: collections.Counter = collections.Counter()
    hard_errors: collections.Counter = collections.Counter()
    benign_errors: collections.Counter = collections.Counter()
    durations: Dict[str, float] = {}
    totals: Dict[str, float] = {}
    slow: List[Tuple[float, str, str, str]] = []
    error_events: List[Dict[str, Any]] = []
    timeline: List[Dict[str, Any]] = []
    start_seconds: Optional[float] = None
    total = 0
    slow_threshold = float(request["options"].get("slowMs", 20)) / 1000.0
    benign_errno = {"ENOENT", "EAGAIN", "EINTR", "ECHILD", "EINPROGRESS", "ENOTTY", "ERESTARTSYS", "ENODATA"}
    for line in lines:
        match = _STRACE_RE.match(line)
        if not match:
            continue
        pid, stamp, name, args, ret, seconds = match.groups()
        total += 1
        counts[name] += 1
        try:
            hh, mm, ss = stamp.split(":")
            absolute = int(hh) * 3600 + int(mm) * 60 + float(ss)
            if start_seconds is None:
                start_seconds = absolute
            rel = max(0.0, absolute - start_seconds)
        except ValueError:
            rel = 0.0
        duration = float(seconds or 0)
        durations[name] = max(durations.get(name, 0), duration)
        totals[name] = totals.get(name, 0.0) + duration
        if ret.startswith("-"):
            errors[name] += 1
            errno_match = re.search(r"-\d+\s+([A-Z][A-Z0-9]+)", ret)
            errno = errno_match.group(1) if errno_match else ""
            benign = errno in benign_errno
            if benign:
                benign_errors[name] += 1
            else:
                hard_errors[name] += 1
                error_events.append({"t": int(rel * 1000), "lane": "错误返回", "label": "%s → %s" % (name, ret), "kind": "error", "dur": round(duration * 1000, 3), "detail": line[:300]})
        is_slow = duration >= slow_threshold and name not in ("clock_nanosleep", "nanosleep")
        if is_slow:
            slow.append((duration, name, ret, args[:160]))
        if len(timeline) < 5000 and name not in ("clock_nanosleep", "nanosleep"):
            timeline.append({
                "t": int(rel * 1000),
                "lane": "系统调用",
                "label": "%s%s" % (name, "" if ret == "0" else " → " + ret),
                "kind": "slow" if is_slow else "ok",
                "dur": round(duration * 1000, 3),
                "detail": (args[:180] if args else ""),
            })
    timeline = _bucket_calls(timeline, 100, "系统调用") + error_events[:40]
    error_rate = (sum(errors.values()) / total * 100) if total else 0
    hard_total = sum(hard_errors.values())
    benign_total = sum(benign_errors.values())
    findings: List[Dict[str, Any]] = []
    if not total:
        findings.append(_finding("warning", "high", "没有捕获到系统调用", "strace 没有解析到调用记录；可能是目标在这段时间没有活动，或 attach 权限不足。", [_tail(err, 800)], "确认进程仍在运行；附加模式需要与分析者同一用户。"))
    if hard_total:
        top = hard_errors.most_common(3)
        severity = "warning" if hard_total >= 3 or error_rate >= 5 else "info"
        findings.append(_finding(severity, "high", "系统调用返回真实错误", "共 %d 次非预期失败，最常见为 %s；这类错误通常需要结合参数和返回码确认。" % (hard_total, "、".join(name for name, _ in top)), ["%s: %d 次" % (name, count) for name, count in top], "优先检查 EACCES/ECONNREFUSED/ETIMEDOUT/ENOSPC 等返回码对应的路径、网络目标、权限与磁盘空间。"))
    elif benign_total:
        top = benign_errors.most_common(3)
        findings.append(_finding("info", "high", "有 %d 次查找未命中（通常正常）" % benign_total, "这些失败以 ENOENT/EAGAIN 等预期探测为主，常见于动态库、locale 与配置文件查找；错误率 %.1f%% 不代表程序有故障。" % error_rate, ["%s: %d 次" % (name, count) for name, count in top], "如果程序行为正常，可忽略；若伴随启动失败，再查看对应路径是否存在。"))
    if slow:
        slow.sort(reverse=True)
        top_slow = slow[:5]
        findings.append(_finding("warning", "high", "存在慢系统调用", "最慢一次 %s 耗时 %.1f ms，超过阈值 %.0f ms。" % (top_slow[0][1], top_slow[0][0] * 1000, slow_threshold * 1000), ["%s: %.1f ms" % (name, seconds * 1000) for seconds, name, _ret, _args in top_slow], "检查慢调用是否在等待磁盘、网络或锁；结合调用参数确认阻塞点。"))
    if total and not findings:
        findings.append(_finding("good", "high", "未发现明显异常", "共 %d 次系统调用，错误率 %.1f%%，没有超过阈值的慢调用。" % (total, error_rate), [], "如需更细的调用链，可缩小追踪范围或延长采样时间。"))
    metrics = [
        _metric("系统调用总数", total, "次", "窗口内捕获到的调用记录数；-f 时包含子进程。"),
        _metric("失败返回", sum(errors.values()), "次", "返回值为负数的调用，包含 ENOENT 等预期探测。"),
        _metric("真实错误", hard_total, "次", "排除 ENOENT/EAGAIN/EINTR 等预期探测后的失败返回。"),
        _metric("失败率", round(error_rate, 1), "%", "失败返回 / 总调用数。"),
        _metric("慢调用", len(slow), "次", "超过慢调用阈值的记录。"),
    ]
    top_calls = counts.most_common(10)
    tables = {"topSyscalls": [{"name": name, "count": count, "errors": errors.get(name, 0), "totalMs": round(totals.get(name, 0) * 1000, 2), "maxMs": round(durations.get(name, 0) * 1000, 2), "avgMs": round(totals.get(name, 0) * 1000 / count, 2)} for name, count in top_calls]}
    if hard_total:
        headline = "捕获 %d 次系统调用，%d 次真实错误" % (total, hard_total)
    elif benign_total:
        headline = "捕获 %d 次系统调用，%d 次查找未命中" % (total, benign_total)
    else:
        headline = "捕获 %d 次系统调用，未发现错误返回" % total
    if slow:
        headline += "，最慢 %.1f ms" % (slow[0][0] * 1000)
    summary = _result(request, os.path.basename(job), headline, metrics, findings, _timeline(timeline), tables, next_commands=_next_commands(request, os.path.basename(job)))
    summary["raw"] = {"strace": "raw/strace.txt"}
    summary["stoppedByLimit"] = run["stoppedByLimit"]
    summary["exitCode"] = run["exitCode"]
    return summary


def _next_target(request: Dict[str, Any], duration: Optional[int] = None) -> str:
    """Build flag order the CLI understands: flags before ``--``, never after."""
    if request["mode"] == "attach":
        parts = ["--pid %s" % request["pid"]]
        if duration:
            parts.append("--duration %d" % duration)
        return " ".join(parts)
    head = ("--duration %d " % duration) if duration else ""
    return head + "-- " + request.get("commandText", "")


def _next_commands(request: Dict[str, Any], job_id: str = "<job-id>") -> List[str]:
    """Concrete follow-ups for the CLI; never leave an empty target template."""
    tool = request["tool"]
    binary = "rk5b+_perf"
    report = "%s report %s" % (binary, job_id)
    if tool == "perf-record":
        return [report, "%s perf record %s" % (binary, _next_target(request, 15))]
    if tool == "perf-stat":
        return [report, "%s perf stat %s" % (binary, _next_target(request, 10))]
    if tool == "tcpdump":
        return [report, "%s tcpdump --interface any --filter 'tcp' --duration 15" % binary]
    if tool == "dmesg":
        return [report, "%s dmesg --level warn --lines 100" % binary]
    if tool == "gdb":
        return [report, "%s gdb %s" % (binary, _next_target(request))]
    if tool == "ltrace":
        return [report, "%s ltrace %s" % (binary, _next_target(request, 10))]
    return [report, "%s strace %s" % (binary, _next_target(request, 10))]


def _run_ltrace(job: str, request: Dict[str, Any], progress) -> Dict[str, Any]:
    _target_alive(request)
    _progress(progress, "正在启动 ltrace 并等待库函数调用……", 15)
    raw = _base(job, "ltrace.txt")
    err = _base(job, "ltrace.stderr.txt")
    options = request["options"]
    argv = [which("ltrace") or "ltrace", "-f", "-tt", "-T", "-s", str(clamp_int(options.get("stringLen"), 32, 4096, 256)), "-o", raw]
    library = str(options.get("library") or "").strip()
    if library:
        argv += ["-l", library]
    if request["mode"] == "attach":
        argv += ["-p", str(request["pid"])]
    else:
        argv += ["--"] + list(request["command"])
    run = _run_timed(argv, int(options.get("duration", 10)), _base(job, "ltrace.stdout.txt"), err, job)
    return _parse_ltrace(job, request, run, raw, err)


_LTRACE_RE = re.compile(r"^\s*(?:(\d+)\s+)?(\d{2}:\d{2}:\d{2}\.\d+)\s+([A-Za-z0-9_@.]+)\((.*)\)\s+=\s+(-?\d+|0x[0-9a-fA-F]+|nil|\?)(?:\s+<([\d.]+)>)?")
_LTRACE_CALL_RE = re.compile(r"^\s*(?:(\d+)\s+)?(\d{2}:\d{2}:\d{2}\.\d+)\s+([A-Za-z0-9_@.]+)\(")


def _parse_ltrace(job: str, request: Dict[str, Any], run: Dict[str, Any], raw: str, err: str) -> Dict[str, Any]:
    lines = _tail(raw, 8_000_000).splitlines()
    counts: collections.Counter = collections.Counter()
    errors: collections.Counter = collections.Counter()
    durations: Dict[str, float] = {}
    totals: Dict[str, float] = {}
    slow: List[Tuple[float, str, str]] = []
    timeline: List[Dict[str, Any]] = []
    start_seconds: Optional[float] = None
    total = 0
    slow_threshold = float(request["options"].get("slowMs", 10)) / 1000.0
    for line in lines:
        match = _LTRACE_RE.match(line)
        if not match:
            continue
        _pid, stamp, name, _args, ret, seconds = match.groups()
        total += 1
        counts[name] += 1
        try:
            hh, mm, ss = stamp.split(":")
            absolute = int(hh) * 3600 + int(mm) * 60 + float(ss)
            if start_seconds is None:
                start_seconds = absolute
            rel = max(0.0, absolute - start_seconds)
        except ValueError:
            rel = 0.0
        duration = float(seconds or 0)
        durations[name] = max(durations.get(name, 0), duration)
        totals[name] = totals.get(name, 0.0) + duration
        is_error = ret.startswith("-") or ret == "?"
        if is_error:
            errors[name] += 1
        if duration >= slow_threshold:
            slow.append((duration, name, ret))
        if len(timeline) < 5000:
            timeline.append({
                "t": int(rel * 1000),
                "lane": "库函数",
                "label": "%s → %s" % (name, ret),
                "kind": "error" if is_error else ("slow" if duration >= slow_threshold else "ok"),
                "dur": round(duration * 1000, 3),
            })
    error_rate = (sum(errors.values()) / total * 100) if total else 0
    findings: List[Dict[str, Any]] = []
    if not total:
        findings.append(_finding("warning", "high", "没有捕获到库函数调用", "ltrace 未解析到记录；目标可能没有调用动态库，或在这段时间没有活动。", [_tail(err, 800)], "确认程序使用动态链接；静态链接程序应使用 strace 或 perf。"))
    if error_rate >= 5:
        findings.append(_finding("warning", "high", "库函数错误率偏高", "共 %d 次异常返回，占 %.1f%%。" % (sum(errors.values()), error_rate), ["%s: %d 次" % item for item in errors.most_common(3)], "检查失败调用的参数与返回值；动态库版本变化也可能导致异常。"))
    if slow:
        slow.sort(reverse=True)
        findings.append(_finding("warning", "high", "存在慢库函数", "最慢 %s 耗时 %.1f ms。" % (slow[0][1], slow[0][0] * 1000), ["%s: %.1f ms" % (name, seconds * 1000) for seconds, name, _ret in slow[:5]], "确认是否在库函数内部等待锁、I/O 或内存分配。"))
    if total and not findings:
        findings.append(_finding("good", "high", "未发现明显异常", "共 %d 次库函数调用，错误率 %.1f%%。" % (total, error_rate), [], "如果仍怀疑慢，可缩小到具体库并延长采样。"))
    metrics = [
        _metric("库函数调用", total, "次", "窗口内捕获到的动态库函数调用数。"),
        _metric("异常返回", sum(errors.values()), "次", "负值、nil 或 ? 返回。"),
        _metric("错误率", round(error_rate, 1), "%", "异常返回 / 总调用数。"),
        _metric("慢调用", len(slow), "次", "超过慢调用阈值的记录。"),
    ]
    tables = {"topFunctions": [{"name": name, "count": count, "maxMs": round(durations.get(name, 0) * 1000, 2)} for name, count in counts.most_common(10)]}
    headline = "捕获 %d 次库函数调用，错误率 %.1f%%" % (total, error_rate)
    if slow:
        headline += "，最慢 %.1f ms" % (slow[0][0] * 1000)
    summary = _result(request, os.path.basename(job), headline, metrics, findings, _timeline(timeline), tables, next_commands=_next_commands(request, os.path.basename(job)))
    summary["raw"] = {"ltrace": "raw/ltrace.txt"}
    summary["stoppedByLimit"] = run["stoppedByLimit"]
    summary["exitCode"] = run["exitCode"]
    return summary


_PERF_STAT_EVENTS = {
    "basic": ["task-clock", "cycles", "instructions"],
    "sched": ["task-clock", "context-switches", "cpu-migrations", "page-faults"],
}


def _run_perf_stat(job: str, request: Dict[str, Any], progress) -> Dict[str, Any]:
    _target_alive(request)
    _progress(progress, "正在采集硬件/软件性能计数……", 15)
    options = request["options"]
    events = _PERF_STAT_EVENTS.get(str(options.get("events") or "basic"), _PERF_STAT_EVENTS["basic"])
    argv = [which("perf") or "perf", "stat", "-x,", "-e", ",".join(events)]
    interval = float(options.get("interval") or 0)
    if interval > 0:
        argv += ["-I", str(max(100, int(interval * 1000)))]
    if request["mode"] == "attach":
        argv += ["-p", str(request["pid"])]
    else:
        argv += ["--"] + list(request["command"])
    out = _base(job, "perf-stat.stdout.txt")
    err = _base(job, "perf-stat.stderr.txt")
    run = _run_timed(argv, int(options.get("duration", 10)), out, err, job)
    parsed = _parse_perf_stat(job, request, run, out, err)
    if not parsed["metrics"]:
        # cycles can be absent on some kernels; task-clock alone still gives
        # a useful answer, so retry once with the minimal event set.
        retry = [which("perf") or "perf", "stat", "-x,", "-e", "task-clock"]
        if request["mode"] == "attach":
            retry += ["-p", str(request["pid"])]
        else:
            retry += ["--"] + list(request["command"])
        out2 = _base(job, "perf-stat-retry.stdout.txt")
        err2 = _base(job, "perf-stat-retry.stderr.txt")
        run2 = _run_timed(retry, int(options.get("duration", 10)), out2, err2, job)
        parsed = _parse_perf_stat(job, request, run2, out2, err2)
        parsed.setdefault("notes", []).append("硬件计数器不可用，已退回只采集 task-clock。")
    return parsed


def _fmt_ms(ms: float) -> str:
    if ms < 1000:
        return "%.2f 毫秒" % ms
    return "%.2f 秒" % (ms / 1000.0)


def _fmt_pct(value: float) -> str:
    if value < 0.1:
        return "<0.1%"
    if value < 10:
        return "%.1f%%" % value
    return "%.0f%%" % value


def _parse_perf_stat(job: str, request: Dict[str, Any], run: Dict[str, Any], out: str, err: str) -> Dict[str, Any]:
    text = _tail(out, 2_000_000) + "\n" + _tail(err, 2_000_000)
    values: Dict[str, Dict[str, Any]] = {}
    unsupported: List[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(",")
        if len(parts) < 4:
            continue
        raw_value, unit, event = parts[0].strip(), parts[1].strip(), parts[2].strip()
        if not raw_value or raw_value.startswith("<"):
            unsupported.append(event)
            continue
        try:
            value = float(raw_value.replace(" ", ""))
        except ValueError:
            continue
        # perf appends a mode suffix such as task-clock:u or cycles:u; the
        # dashboard and CLI refer to the base event name.
        event = event.split(":", 1)[0]
        if event in values and event not in ("seconds time elapsed",):
            values[event]["value"] += value
        else:
            values[event] = {"value": value, "unit": unit, "raw": raw_value}
    duration_s = max(0.001, float(request["options"].get("duration", 10)))
    task_ms = values.get("task-clock", {}).get("value", 0.0)
    if values.get("task-clock", {}).get("unit") in ("sec", "seconds"):
        task_ms *= 1000.0
    cycles = values.get("cycles", {}).get("value", 0.0)
    instructions = values.get("instructions", {}).get("value", 0.0)
    context = values.get("context-switches", {}).get("value", 0.0)
    migrations = values.get("cpu-migrations", {}).get("value", 0.0)
    faults = values.get("page-faults", {}).get("value", 0.0)
    ipc = (instructions / cycles) if cycles > 0 else 0.0
    # For a launched program the sampling window is much longer than its life;
    # use the actual run window so the CPU share is not diluted to zero.
    window_s = duration_s if request["mode"] == "attach" else max(0.001, run.get("elapsedMs", int(duration_s * 1000)) / 1000.0)
    cpu_pct = (task_ms / (window_s * 1000.0) * 100.0) if task_ms > 0 else 0.0
    findings: List[Dict[str, Any]] = []
    if not values:
        evidence = [line for line in text.splitlines() if "not supported" in line.lower() or "error" in line.lower()][:3]
        findings.append(_finding("warning", "high", "没有采集到性能计数", "perf stat 没有返回可解析的事件；可能是内核未开放 PMU，或目标在采样窗口内没有运行。", evidence or [_tail(err, 600)], "先用 `perf stat -e task-clock -- sleep 1` 检查权限；再确认目标进程仍在运行。"))
    if task_ms > 0 and cpu_pct < 30 and request["mode"] == "attach":
        findings.append(_finding("info", "medium", "目标大部分时间不在 CPU 上", "采样窗口 %.0f 秒内只累计了 %s CPU 时间（%s），可能主要在睡眠、等 I/O 或等锁。" % (duration_s, _fmt_ms(task_ms), _fmt_pct(cpu_pct)), ["task-clock: %s / %.0f 秒" % (_fmt_ms(task_ms), duration_s)], "结合 strace 观察阻塞调用，或检查磁盘与网络延迟。"))
    if cycles > 0 and instructions > 0 and ipc < 0.8:
        short = window_s < 1.0 or cycles < 1_000_000
        if short:
            findings.append(_finding("info", "low", "IPC 偏低（样本较短）", "只采到 %.2f 秒、%.0f 个周期；启动/动态链接阶段的 IPC 天然偏低，这个值不足以判断长期瓶颈。" % (window_s, cycles), ["instructions: %.0f" % instructions, "cycles: %.0f" % cycles, "IPC: %.2f" % ipc], "把采样时长增加到 5–10 秒，或改用 perf record 看热点函数。"))
        else:
            findings.append(_finding("warning", "high", "每周期指令数偏低", "IPC 为 %.2f，说明 CPU 经常停下来等内存、分支或依赖链。" % ipc, ["instructions: %.0f" % instructions, "cycles: %.0f" % cycles, "IPC: %.2f" % ipc], "优先检查缓存命中、随机内存访问和频繁的小函数调用。"))
    if context > 0 and context / duration_s > 3000:
        findings.append(_finding("info", "medium", "上下文切换较频繁", "平均每秒 %.0f 次上下文切换，可能存在锁竞争、线程过多或频繁阻塞唤醒。" % (context / duration_s), ["context-switches: %.0f / %.0f 秒" % (context, duration_s)], "用 perf sched 或 strace 观察 futex、调度与阻塞点。"))
    if faults > 0 and faults / duration_s > 1000:
        findings.append(_finding("info", "medium", "缺页次数较多", "平均每秒 %.0f 次缺页，可能来自首次访问、内存压力或频繁映射。" % (faults / duration_s), ["page-faults: %.0f" % faults], "检查内存分配模式、mmap 与容器内存限制。"))
    if unsupported:
        findings.append(_finding("info", "high", "部分事件不可用", "以下事件在当前内核不可用：%s。" % "、".join(sorted(set(unsupported))), unsupported[:5], "使用 task-clock 和调度事件，或换用 perf record 采样。"))
    if values and not findings:
        if cycles > 0 and instructions > 0:
            findings.append(_finding("good", "high", "性能计数在正常范围", "CPU 时间占比 %s，IPC %.2f，未触发异常阈值。" % (_fmt_pct(cpu_pct), ipc), [], "如需定位具体热点，继续使用 perf record 采样。"))
        else:
            findings.append(_finding("info", "high", "只采集到软件计数", "拿到了 task-clock，但当前内核没有返回 cycles/instructions，无法判断 IPC；CPU 时间与上下文切换仍可用于横向对比。", ["task-clock: %s" % _fmt_ms(task_ms)], "如需指令级热点，改用 perf record 采样并确保目标带 -g 符号。"))
    metrics: List[Dict[str, Any]] = []
    if task_ms:
        if task_ms < 1000:
            metrics.append(_metric("CPU 时间", round(task_ms, 2), "毫秒", "目标实际占用 CPU 的时间。"))
        else:
            metrics.append(_metric("CPU 时间", round(task_ms / 1000.0, 2), "秒", "目标实际占用 CPU 的时间。"))
    if cycles:
        metrics.append(_metric("CPU 周期", int(cycles), "周期", "硬件周期计数。"))
    if instructions:
        metrics.append(_metric("执行指令", int(instructions), "条", "退休指令数。"))
    if cycles and instructions:
        metrics.append(_metric("IPC", round(ipc, 2), "", "每周期执行指令数；越高通常越高效。"))
    if context:
        metrics.append(_metric("上下文切换", int(context), "次", "CPU 从一个任务切到另一个任务的次数。"))
    if faults:
        metrics.append(_metric("缺页", int(faults), "次", "访问尚未映射的页时触发。"))
    if cpu_pct:
        metrics.append(_metric("CPU 占比", round(cpu_pct, 1), "%", "CPU 时间 / 采样时长。"))
    headline = "CPU 时间 %s，占比 %s" % (_fmt_ms(task_ms), _fmt_pct(cpu_pct))
    if cycles and instructions:
        headline += "，IPC %.2f" % ipc
    if context:
        headline += "，上下文切换 %d 次" % int(context)
    summary = _result(request, os.path.basename(job), headline, metrics, findings, [], {}, _next_commands(request, os.path.basename(job)))
    summary["raw"] = {"perfStat": "raw/perf-stat.stderr.txt"}
    summary["stoppedByLimit"] = run["stoppedByLimit"]
    summary["exitCode"] = run["exitCode"]
    summary["notes"] = ["perf stat 自身有少量开销，绝对值适合横向比较，不宜当作业务精确耗时。"]
    return summary


def _run_perf_record(job: str, request: Dict[str, Any], progress) -> Dict[str, Any]:
    _target_alive(request)
    _progress(progress, "正在采样调用栈（perf record）……", 10)
    options = request["options"]
    data = _base(job, "perf.data")
    argv = [which("perf") or "perf", "record", "-o", data, "-e", str(options.get("event") or "cycles"), "-F", str(clamp_int(options.get("frequency"), 1, 999, 99))]
    if options.get("callGraph", True):
        argv.append("-g")
    if request["mode"] == "attach":
        argv += ["-p", str(request["pid"])]
    else:
        argv += ["--"] + list(request["command"])
    run = _run_timed(argv, int(options.get("duration", 10)), _base(job, "perf-record.stdout.txt"), _base(job, "perf-record.stderr.txt"), job)
    _progress(progress, "正在整理热点与调用栈……", 55)
    report = _perf_report(data, job, request)
    _progress(progress, "正在生成火焰图数据……", 75)
    flame = _perf_flame(data, job, request)
    return _assemble_perf_record(job, request, run, report, flame)


def _perf_report(data: str, job: str, request: Dict[str, Any]) -> Dict[str, Any]:
    argv = [which("perf") or "perf", "report", "--stdio", "--no-children", "-g", "none", "--percent-limit", "0.1", "-i", data, "--sort", "dso,symbol"]
    out = _base(job, "perf-report.txt")
    err = _base(job, "perf-report.stderr.txt")
    run = _run_timed(argv, 20, out, err, job)
    text = _tail(out, 4_000_000)
    rows: List[Dict[str, Any]] = []
    for line in text.splitlines():
        match = re.match(r"^\s*([\d.]+)%\s+(.*)$", line)
        if not match:
            continue
        parts = [part.strip() for part in re.split(r"\s{2,}", match.group(2).strip()) if part.strip()]
        if len(parts) < 2:
            continue
        overhead = float(match.group(1))
        dso = parts[0][:160]
        symbol = parts[1][:200]
        # perf annotates the symbol kind as [.] user, [k] kernel, [g] guest.
        symbol = re.sub(r"^\[[^\]]\]\s+", "", symbol)
        if symbol.startswith("0x"):
            symbol = ("%s+%s" % (dso, symbol)) if dso != "[unknown]" else symbol
        if symbol in ("-", ""):
            symbol = "未知地址"
        rows.append({"overhead": overhead, "dso": dso, "symbol": symbol})
    return {"rows": rows[:100], "exitCode": run["exitCode"], "text": text[:4000], "stderr": _tail(err, 1200)}


def _perf_flame(data: str, job: str, request: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    argv = [which("perf") or "perf", "script", "-i", data]
    out = _base(job, "perf-script.txt")
    err = _base(job, "perf-script.stderr.txt")
    _run_timed(argv, 30, out, err, job)
    text = _tail(out, 16_000_000)
    stacks: List[str] = []
    current: List[str] = []
    for line in text.splitlines() + [""]:
        match = re.match(r"^\s+[0-9a-fA-F]+\s+(.+?)(?:\s+\(([^)]*)\))?\s*$", line)
        if match:
            symbol = match.group(1).strip()
            dso = (match.group(2) or "").strip()
            if symbol in ("[unknown]", "unknown", "??", ""):
                symbol = dso.rsplit("/", 1)[-1] if dso and dso != "[unknown]" else "未知地址"
            if symbol and "=>" not in symbol:
                if not current or current[-1] != symbol:
                    current.append(symbol[:160])
            continue
        if not line.strip() and current:
            stacks.append(";".join(reversed(current[-20:])))
            current = []
        elif not line.strip():
            current = []
    if not stacks:
        return None
    counts = collections.Counter(stacks)
    root: Dict[str, Any] = {"name": "全部样本", "value": 0, "children": []}
    index: Dict[Tuple[str, ...], Dict[str, Any]] = {(): root}
    for stack, count in counts.most_common(4000):
        parts = [part for part in stack.split(";") if part]
        if not parts:
            continue
        root["value"] += count
        parent_key: Tuple[str, ...] = ()
        for part in parts:
            key = parent_key + (part,)
            child = index.get(key)
            if child is None:
                child = {"name": part, "value": 0, "children": []}
                index[key] = child
                index[parent_key]["children"].append(child)
                if len(index) > 5000:
                    break
            child["value"] += count
            parent_key = key
    return root


def _assemble_perf_record(job: str, request: Dict[str, Any], run: Dict[str, Any], report: Dict[str, Any], flame: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    rows = report["rows"]
    top_n = clamp_int(request["options"].get("topN"), 5, 100, 20)
    table_rows = [{"symbol": row["symbol"], "dso": row["dso"], "overhead": row["overhead"]} for row in rows[:top_n]]
    findings: List[Dict[str, Any]] = []
    if not rows:
        evidence = [line for line in (report.get("stderr") or "").splitlines() if line.strip()][:4]
        findings.append(_finding("warning", "high", "没有解析到采样样本", "perf 没有产生可读的热点。目标可能运行时间太短、没有触发采样，或采样事件不被内核支持。", evidence or ["perf report 没有返回热点行"], "确认目标确实在 CPU 上运行；尝试 task-clock 事件或延长采样时间。程序带 -g 编译可改善符号。"))
    else:
        top = rows[0]
        findings.append(_finding("info", "high", "最高热点：%s" % top["symbol"], "该符号占自身采样 %.1f%%，来自 %s。" % (top["overhead"], top["dso"]), ["%s  %.1f%%" % (row["symbol"], row["overhead"]) for row in rows[:5]], "优先检查该函数的算法复杂度、循环与内存访问；用 perf annotate 查看指令级热点。"))
        if top["symbol"].startswith("0x") or top["dso"] == "[unknown]" or top["symbol"] in ("[unknown]", "unknown", "??"):
            findings.append(_finding("warning", "high", "热点符号缺失", "采样到了地址，但目标或内核没有可用的调试符号；目前只能定位到模块/地址。", ["%s  %s" % (row["dso"], row["symbol"]) for row in rows[:3]], "给目标程序加 -g 重新编译，并保留未 strip 的二进制；内核热点需要对应 debuginfo，至少保留 perf.data 供离线分析。"))
        system_rows = [row for row in rows[:10] if row["dso"].startswith(("/usr/lib", "/lib", "[kernel"))]
        if system_rows:
            findings.append(_finding("info", "medium", "热点集中在系统库/内核", "前 %d 个热点里有 %d 个来自系统库或内核，可能是在等分配器、锁、系统调用或内核路径。" % (min(10, len(rows)), len(system_rows)), ["%s  %s  %.1f%%" % (row["dso"], row["symbol"], row["overhead"]) for row in system_rows[:4]], "结合 strace 检查系统调用；若热点在 libc，观察 malloc/free 与锁竞争。"))
    metrics = [
        _metric("采样事件", str(request["options"].get("event") or "cycles"), "", "perf record 使用的采样事件。"),
        _metric("热点符号", len(rows), "个", "perf report 解析到的符号数量。"),
        _metric("最高热点占比", round(rows[0]["overhead"], 1) if rows else 0, "%", "self 采样占比最高的符号。"),
    ]
    headline = "采样到 %d 个热点符号" % len(rows)
    if rows:
        headline += "，最高是 %s（%.1f%%）" % (rows[0]["symbol"], rows[0]["overhead"])
    tables = {"topSymbols": table_rows}
    summary = _result(request, os.path.basename(job), headline, metrics, findings, [], tables, _next_commands(request, os.path.basename(job)))
    summary["raw"] = {"perfData": "raw/perf.data", "perfReport": "raw/perf-report.txt", "perfScript": "raw/perf-script.txt"}
    summary["flame"] = flame
    summary["stoppedByLimit"] = run["stoppedByLimit"]
    summary["exitCode"] = run["exitCode"]
    summary["notes"] = ["火焰图基于 perf script 的调用栈样本聚合；样本越少，分支越不稳定。", "建议目标带 -g 编译；未 strip 的动态库符号通常可解析。"]
    return summary


def _run_tcpdump(job: str, request: Dict[str, Any], progress) -> Dict[str, Any]:
    if not os.path.isfile(PRIVATE_TCPDUMP) or not os.access(PRIVATE_TCPDUMP, os.X_OK):
        raise RuntimeError("私有 tcpdump 副本不可用，无法抓包；请先运行部署脚本安装 cap_net_raw 副本。")
    options = request["options"]
    interface = str(options.get("interface") or "any")
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,32}", interface):
        raise RuntimeError("网卡名称无效")
    pcap = _base(job, "capture.pcap")
    text_path = _base(job, "tcpdump.txt")
    err = _base(job, "tcpdump.stderr.txt")
    argv = [PRIVATE_TCPDUMP, "-i", interface, "-w", pcap, "-U", "-s", str(clamp_int(options.get("snaplen"), 64, 262144, 128)), "-c", str(clamp_int(options.get("packetCount"), 1, 200000, 2000)), "-p"]
    filter_text = str(options.get("filter") or "").strip()
    if filter_text:
        argv.append(filter_text)
    _progress(progress, "正在抓包（tcpdump，私有 cap_net_raw 副本）……", 15)
    run = _run_timed(argv, int(options.get("duration", 10)), text_path, err, job)
    _progress(progress, "正在解析报文并生成会话摘要……", 60)
    return _parse_tcpdump(job, request, run, pcap, err)


def _parse_tcpdump(job: str, request: Dict[str, Any], run: Dict[str, Any], pcap: str, err: str) -> Dict[str, Any]:
    if not os.path.exists(pcap) or os.path.getsize(pcap) == 0:
        detail = _tail(err, 1200).strip() or "没有生成 pcap 文件"
        findings = [_finding("warning", "high", "没有抓到报文", "tcpdump 没有产生有效 pcap；可能是网卡选择、过滤器过严，或没有流量。", [detail], "确认接口名称与过滤器；先用 `tcpdump -i any -c 5` 验证。")]
        summary = _result(request, os.path.basename(job), "没有抓到报文", [_metric("报文数", 0, "个")], findings, [], {}, _next_commands(request, os.path.basename(job)))
        summary["raw"] = {"pcap": "raw/capture.pcap", "stderr": "raw/tcpdump.stderr.txt"}
        return summary
    proc = subprocess.run(
        [PRIVATE_TCPDUMP, "-nn", "-tt", "-vv", "-r", pcap, "-c", "20000"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
    )
    text = (proc.stdout or b"").decode("utf-8", "replace")
    lines = text.splitlines()
    conversations: Dict[str, Dict[str, Any]] = {}
    timeline: List[Dict[str, Any]] = []
    first_ts: Optional[float] = None
    resets = 0
    zero_window = 0
    retransmits = 0
    packets = 0
    bytes_total = 0
    last_seq: Dict[str, str] = {}
    # `tcpdump -vv` prints the IP header and the transport line separately.
    # Join continuation lines first, otherwise source/destination, flags and
    # seq are split across records.
    packet_lines: List[str] = []
    current: Optional[str] = None
    for line in lines:
        if not line or line.startswith("reading from file"):
            continue
        if re.match(r"^\d+\.\d+\s+", line):
            if current:
                packet_lines.append(current)
            current = line
        elif current is not None:
            current += " " + line.strip()
    if current:
        packet_lines.append(current)
    for packet in packet_lines:
        packets += 1
        stamp_match = re.match(r"^(\d+\.\d+)\s+", packet)
        ts = float(stamp_match.group(1)) if stamp_match else 0.0
        if first_ts is None:
            first_ts = ts
        rel_ms = int(max(0.0, (ts - (first_ts or ts))) * 1000)
        proto = "IP"
        match = re.search(r"IP6?\b.*?([0-9A-Fa-f:.]+)\.(\d+)\s+>\s+([0-9A-Fa-f:.]+)\.(\d+):\s*(.*)$", packet)
        if match:
            src, sport, dst, dport, detail = match.groups()
            proto = "TCP" if "Flags [" in packet else ("UDP" if "UDP" in packet else "IP")
            key = "%s:%s → %s:%s %s" % (src, sport, dst, dport, proto)
        else:
            key = "其他 / 非 IP 报文"
            detail = packet
        length_match = re.search(r"length\s+(\d+)", packet)
        size = int(length_match.group(1)) if length_match else max(0, len(packet))
        bytes_total += size
        item = conversations.setdefault(key, {"conversation": key, "packets": 0, "bytes": 0, "resets": 0, "zeroWindow": 0})
        item["packets"] += 1
        item["bytes"] += size
        flags_match = re.search(r"Flags \[([^\]]+)\]", packet)
        flags = flags_match.group(1) if flags_match else ""
        kind = "ok"
        if "R" in flags:
            resets += 1
            item["resets"] += 1
            kind = "error"
        if "win 0" in packet:
            zero_window += 1
            item["zeroWindow"] += 1
            kind = "warning"
        seq_match = re.search(r"seq\s+(\d+)", packet)
        if seq_match and proto == "TCP" and size > 0:
            previous = last_seq.get(key)
            if previous == seq_match.group(1):
                retransmits += 1
                kind = "warning"
            last_seq[key] = seq_match.group(1)
        if len(timeline) < 6000:
            timeline.append({"t": rel_ms, "lane": "报文", "label": key, "kind": kind, "dur": 0, "bytes": size, "flags": flags})
    duration_s = max(0.001, (max((event["t"] for event in timeline), default=0) / 1000.0))
    timeline = _bucket_tcpdump(timeline)
    findings: List[Dict[str, Any]] = []
    if packets == 0:
        findings.append(_finding("warning", "high", "pcap 中没有报文", "抓包文件存在但没有解析到报文。", [], "检查接口和过滤器；确认目标流量确实经过该接口。"))
    if resets:
        ratio = resets / packets * 100
        findings.append(_finding("warning" if ratio >= 1 else "info", "high", "检测到 TCP RST", "共 %d 个 RST（%.1f%%），通常表示连接被拒绝、端口未监听或服务提前关闭。" % (resets, ratio), ["%s  %d 次 RST" % (key, item["resets"]) for key, item in conversations.items() if item["resets"]][:4], "检查目标端口是否监听、服务日志与中间设备；RST 也可能来自对端主动关闭。"))
    if zero_window:
        findings.append(_finding("warning", "high", "出现零窗口", "有 %d 个报文宣告 win 0，接收端处理不过来或应用没有及时读取。" % zero_window, ["win 0 × %d" % zero_window], "检查接收端 CPU、缓冲区与读取循环；必要时增大 socket buffer。"))
    if retransmits:
        findings.append(_finding("warning", "medium", "疑似 TCP 重传", "发现 %d 个序号重复且带负载的报文（近似判断，需结合 pcap 确认）。" % retransmits, ["疑似重传 %d 个" % retransmits], "检查链路丢包、拥塞和接收窗口；用 Wireshark 查看 tcp.analysis.retransmission。"))
    if packets and not findings:
        findings.append(_finding("good", "high", "未发现明显网络异常", "抓取 %d 个报文，没有 RST、零窗口或明显重传。" % packets, [], "如果业务仍异常，可缩小过滤器到具体端口，或延长抓包时间。"))
    metrics = [
        _metric("报文数", packets, "个", "pcap 中解析到的报文数。"),
        _metric("流量", human_bytes(bytes_total), "", "按报文 length 字段累计，不包含链路层开销。"),
        _metric("会话数", len(conversations), "个", "按源/目的地址、端口与协议聚合。"),
        _metric("RST", resets, "个", "TCP 连接重置标志。"),
        _metric("疑似重传", retransmits, "个", "相同会话连续相同 seq 且带负载的近似判断。"),
    ]
    top = sorted(conversations.values(), key=lambda item: (item["bytes"], item["packets"]), reverse=True)[:10]
    tables = {"conversations": [{"conversation": item["conversation"], "packets": item["packets"], "bytes": item["bytes"], "resets": item["resets"]} for item in top]}
    headline = "捕获 %d 个报文，%d 个会话" % (packets, len(conversations))
    if resets:
        headline += "，%d 个 RST" % resets
    summary = _result(request, os.path.basename(job), headline, metrics, findings, _timeline(timeline), tables, _next_commands(request, os.path.basename(job)))
    summary["raw"] = {"pcap": "raw/capture.pcap", "tcpdumpText": "raw/tcpdump.txt"}
    summary["stoppedByLimit"] = run["stoppedByLimit"]
    summary["exitCode"] = run["exitCode"]
    summary["notes"] = ["pcap 可在 Wireshark 中打开；面板只提供 admin 下载。", "重传为启发式判断，精确结论以 Wireshark 的 tcp.analysis 为准。"]
    return summary


def _bucket_tcpdump(events: List[Dict[str, Any]], bucket_ms: int = 500) -> List[Dict[str, Any]]:
    if not events:
        return []
    buckets: Dict[int, Dict[str, Any]] = {}
    for event in events:
        bucket = (event["t"] // bucket_ms) * bucket_ms
        item = buckets.setdefault(bucket, {"t": bucket, "lane": "报文速率", "count": 0, "bytes": 0, "errors": 0, "kind": "ok"})
        item["count"] += 1
        item["bytes"] += event.get("bytes", 0)
        if event.get("kind") == "error":
            item["errors"] += 1
            item["kind"] = "error"
        elif event.get("kind") == "warning" and item["kind"] != "error":
            item["kind"] = "warning"
    result = []
    for bucket in sorted(buckets):
        item = buckets[bucket]
        item["label"] = "%d 包 · %s" % (item["count"], human_bytes(item["bytes"]))
        item["dur"] = bucket_ms
        result.append(item)
    return result


_DMESG_LEVELS = ("emerg", "alert", "crit", "err", "warn", "notice", "info", "debug")


def _run_dmesg(job: str, request: Dict[str, Any], progress) -> Dict[str, Any]:
    _progress(progress, "正在读取内核日志……", 20)
    out = _base(job, "dmesg.txt")
    err = _base(job, "dmesg.stderr.txt")
    run = _run_timed([which("dmesg") or "dmesg", "--time-format", "iso"], 8, out, err, job)
    text = _tail(out, 2_000_000)
    if not text.strip():
        text = _tail(err, 200_000)
    options = request["options"]
    level = str(options.get("level") or "all")
    keyword = str(options.get("grep") or "").strip().lower()
    lines = text.splitlines()
    options = request["options"]
    line_limit = int(options.get("lines") or 2000)
    lines = lines[-max(1, min(20000, line_limit)):]
    events: List[Dict[str, Any]] = []
    categories: collections.Counter = collections.Counter()
    findings: List[Dict[str, Any]] = []
    first_ts: Optional[float] = None
    for line in lines:
        lower = line.lower()
        if keyword and keyword not in lower:
            continue
        severity = "info"
        category = "一般"
        if any(word in lower for word in ("out of memory", "oom-kill", "killed process")):
            severity, category = "critical", "内存"
        elif any(word in lower for word in ("i/o error", "blk_update_request", "mmc", "ata error", "ext4-fs error", "remount-ro")):
            severity, category = "warning", "存储"
        elif any(word in lower for word in ("thermal", "throttl", "temperature")):
            severity, category = "warning", "温度/降频"
        elif any(word in lower for word in ("segfault", "general protection fault", "kernel panic", "oops")):
            severity, category = "critical", "崩溃"
        elif any(word in lower for word in ("usb", "xhci", "reset")):
            severity, category = "info", "USB/复位"
        elif any(word in lower for word in ("error", "failed", "failure", "timeout", "denied")):
            severity, category = "warning", "错误"
        elif "warn" in lower:
            severity, category = "warning", "警告"
        if level == "err" and severity != "critical":
            continue
        if level == "warn" and severity not in ("critical", "warning"):
            continue
        categories[category] += 1
        stamp = _parse_dmesg_time(line)
        if stamp is not None:
            if first_ts is None:
                first_ts = stamp
            rel = int(max(0.0, stamp - first_ts) * 1000)
        else:
            rel = len(events) * 10
        message = re.sub(r"^\[[^\]]+\]\s*", "", line)
        message = re.sub(r"^\S+[T ]\S+\s+", "", message)
        events.append({"t": rel, "lane": category, "label": message[:180], "kind": "critical" if severity == "critical" else ("warning" if severity == "warning" else "ok"), "dur": 0})
    if any(item["kind"] == "critical" and "内存" in item.get("lane", "") for item in events):
        oom = [item for item in events if "内存" in item.get("lane", "")]
        findings.append(_finding("critical", "high", "发现 OOM / 内存不足", "内核日志显示内存压力导致进程被终止；这会让应用突然消失或卡死。", [item["label"] for item in oom[:4]], "检查内存占用最高的进程；降低缓存/并发，或增加 swap（会牺牲性能）。"))
    storage = [item for item in events if item.get("lane") == "存储"]
    if storage:
        findings.append(_finding("warning", "high", "发现存储错误", "内核报告了 I/O 错误、掉盘或文件系统异常；可能导致读写卡顿。", [item["label"] for item in storage[:4]], "检查 dmesg 中的设备名、SMART 与线缆/供电；避免在故障盘上继续写入。"))
    thermal = [item for item in events if item.get("lane") == "温度/降频"]
    if thermal:
        findings.append(_finding("warning", "high", "发现温度/降频事件", "内核记录了热降频或温度告警；持续高温会让性能明显下降。", [item["label"] for item in thermal[:4]], "检查风扇与散热片；用面板温控页确认当前温度。"))
    crash = [item for item in events if item.get("lane") == "崩溃"]
    if crash:
        findings.append(_finding("critical", "high", "发现内核崩溃/段错误", "内核日志包含 oops、panic 或段错误；需要结合完整日志与复现步骤。", [item["label"] for item in crash[:4]], "保留完整 dmesg；如果是用户态段错误，用 gdb 附加或打开 core dump 分析。"))
    handled = {"内存", "存储", "温度/降频", "崩溃"}
    other = [item for item in events if item.get("kind") in ("warning", "critical") and item.get("lane") not in handled]
    if other:
        findings.append(_finding("warning", "medium", "发现 %d 条其他错误/警告日志" % len(other), "这些日志命中 error/failed/timeout/denied/warn 等关键词，但未归入 OOM、存储、温度或崩溃；需要结合上下文判断是否为瞬时噪声。", [item["label"] for item in other[:4]], "按时间与设备名回看相邻日志；若与复现时间吻合，再结合 strace/perf 定位用户态调用。"))
    if not findings:
        findings.append(_finding("good", "high", "未发现明显内核异常", "共读取 %d 行日志，没有 OOM、存储、温度或崩溃关键词。" % len(lines), [], "如果应用仍异常，请结合 strace/perf 观察用户态行为。"))
    metrics = [
        _metric("读取行数", len(lines), "行", "dmesg 原始输出行数。"),
        _metric("异常事件", sum(1 for item in events if item["kind"] in ("warning", "critical")), "条", "命中异常关键词的日志条数。"),
        _metric("OOM", categories.get("内存", 0), "条", "内存不足相关日志。"),
        _metric("存储错误", categories.get("存储", 0), "条", "I/O、mmc、文件系统错误。"),
        _metric("温度/降频", categories.get("温度/降频", 0), "条", "thermal 与 throttling 日志。"),
    ]
    tables = {"categories": [{"category": name, "count": count} for name, count in categories.most_common()]}
    headline = "读取 %d 行内核日志，%d 条异常" % (len(lines), metrics[1]["value"])
    summary = _result(request, os.path.basename(job), headline, metrics, findings, _timeline(events), tables, _next_commands(request, os.path.basename(job)))
    summary["raw"] = {"dmesg": "raw/dmesg.txt"}
    summary["exitCode"] = run["exitCode"]
    summary["notes"] = ["dmesg 时间戳来自内核环形缓冲区；重启后旧日志会消失。", "异常关键词是规则匹配，需结合上下文确认。"]
    return summary


def _parse_dmesg_time(line: str) -> Optional[float]:
    match = re.match(r"^\[?\s*(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})[,.](\d+)", line)
    if not match:
        return None
    try:
        import datetime as dt
        value = dt.datetime.strptime(match.group(1) + " " + match.group(2), "%Y-%m-%d %H:%M:%S")
        return value.timestamp() + int(match.group(3)) / 1e6
    except ValueError:
        return None


_GDB_SIGNAL_RE = re.compile(r"received signal (SIG[A-Z0-9]+)")
_GDB_THREAD_RE = re.compile(r"^Thread\s+(\d+)\b", re.I)
_GDB_FRAME_RE = re.compile(r"^#(\d+)\s+(?:0x[0-9a-fA-F]+\s+in\s+)?([^\s(]+)\s*(?:\([^)]*\))?\s*(?:at\s+([^\s]+))?")


def _run_gdb(job: str, request: Dict[str, Any], progress) -> Dict[str, Any]:
    _target_alive(request)
    _progress(progress, "正在让 gdb 抓取线程与调用栈……", 20)
    out = _base(job, "gdb.txt")
    err = _base(job, "gdb.stderr.txt")
    depth = clamp_int(request["options"].get("depth"), 3, 100, 20)
    argv = [which("gdb") or "gdb", "-q", "-batch", "-ex", "set pagination off", "-ex", "set confirm off"]
    backtrace = []
    if request["options"].get("threads", "all") == "all":
        backtrace += ["-ex", "thread apply all bt %d" % depth]
    else:
        backtrace += ["-ex", "bt %d" % depth]
    if request["options"].get("registers", True):
        backtrace += ["-ex", "info registers"]
    if request["mode"] == "attach":
        argv += backtrace + ["-p", str(request["pid"])]
    else:
        # Run first, then let SIGINT (sent by the time limit) stop the target.
        # GDB stays in batch mode and executes the remaining -ex commands.
        argv += ["-ex", "run"] + backtrace
        argv += ["--args"] + list(request["command"])
    run = _run_timed(argv, int(request["options"].get("duration", 10)), out, err, job)
    text = _tail(out, 2_000_000) + "\n" + _tail(err, 2_000_000)
    return _parse_gdb(job, request, run, text)


def _parse_gdb(job: str, request: Dict[str, Any], run: Dict[str, Any], text: str) -> Dict[str, Any]:
    lines = text.splitlines()
    signal_name = ""
    signal_line = ""
    threads: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    frames_total = 0
    for line in lines:
        signal_match = _GDB_SIGNAL_RE.search(line)
        if signal_match:
            signal_name = signal_match.group(1)
            signal_line = line.strip()
            continue
        thread_match = _GDB_THREAD_RE.match(line.strip())
        if thread_match:
            name_match = re.search(r'"([^"]*)"', line)
            lwp_match = re.search(r"LWP\s+(\d+)", line)
            current = {"id": int(thread_match.group(1)), "name": (name_match.group(1) if name_match else ""), "lwp": lwp_match.group(1) if lwp_match else "", "frames": []}
            threads.append(current)
            continue
        frame_match = _GDB_FRAME_RE.match(line.strip())
        if frame_match and current is not None:
            current["frames"].append({"level": int(frame_match.group(1)), "function": frame_match.group(2), "file": frame_match.group(3) or ""})
            frames_total += 1
    if not threads:
        # -batch "thread apply all bt" prints frames without thread headers when
        # there is only one thread; synthesize a thread so the result is useful.
        frames = []
        for line in lines:
            match = _GDB_FRAME_RE.match(line.strip())
            if match:
                frames.append({"level": int(match.group(1)), "function": match.group(2), "file": match.group(3) or ""})
        if frames:
            threads.append({"id": 1, "name": "", "lwp": "", "frames": frames})
            frames_total = len(frames)
    findings: List[Dict[str, Any]] = []
    if "ptrace: Operation not permitted" in text or "Could not attach" in text:
        findings.append(_finding("critical", "high", "无法附加到目标进程", "gdb 没有权限或目标状态不允许 ptrace；常见于 Yama 限制、不同用户或进程已退出。", [line for line in lines if "ptrace" in line or "attach" in line][:3], "确认目标属于当前用户且仍在运行；必要时调整 ptrace_scope，但不要为分析降低系统整体安全。"))
    intentional_stop = request["mode"] == "launch" and run.get("stoppedByLimit") and signal_name == "SIGINT"
    if signal_name and not intentional_stop:
        findings.append(_finding("critical", "high", "捕获到崩溃信号 %s" % signal_name, "目标收到 %s，通常代表非法内存访问、主动终止或硬件异常。" % signal_name, [signal_line], "查看 #0 帧与寄存器；用带 -g 的二进制和 addr2line 还原行号，再构造最小复现。"))
    def primary(thread: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        for frame in thread.get("frames", []):
            if frame.get("function") not in ("", "??"):
                return frame
        return thread["frames"][0] if thread.get("frames") else None

    if threads:
        top = primary(threads[0])
        if top:
            findings.append(_finding("info", "high", "线程 1 停在 %s" % top["function"], "共抓取 %d 个线程、%d 层调用栈；这是当前现场，不一定是根因。" % (len(threads), frames_total), ["%s  %s" % (thread["id"], (primary(thread) or {}).get("function", "无栈")) for thread in threads[:5]], "结合业务状态判断该位置是在正常等待还是异常阻塞；必要时连续抓取两次对比。"))
        sleep_wait = [thread for thread in threads if any(word in (primary(thread) or {}).get("function", "") for word in ("clock_nanosleep", "nanosleep"))]
        other_wait = [thread for thread in threads if any(word in (primary(thread) or {}).get("function", "") for word in ("futex", "pthread_cond", "poll", "select", "epoll_wait"))]
        if sleep_wait:
            findings.append(_finding("info", "medium", "线程处于主动休眠", "%d 个线程停在 nanosleep/clock_nanosleep；如果这是 sleep、定时器或退避逻辑，属于预期等待，不是死锁。" % len(sleep_wait), ["线程 %s: %s" % (thread["id"], (primary(thread) or {}).get("function", "")) for thread in sleep_wait[:5]], "确认休眠时长是否符合业务预期；如果应用本应响应请求却一直休眠，再检查定时器与唤醒条件。"))
        if other_wait:
            findings.append(_finding("info", "medium", "多个线程停在等待原语", "%d 个线程停在 futex/条件变量/IO 等待；如果业务没有进展，可能存在死锁或漏唤醒。" % len(other_wait), ["线程 %s: %s" % (thread["id"], (primary(thread) or {}).get("function", "")) for thread in other_wait[:5]], "检查锁顺序、条件变量唤醒与超时；可间隔数秒再抓一次，观察是否始终不动。"))
    if not threads:
        findings.append(_finding("warning", "high", "没有解析到调用栈", "gdb 没有返回线程/栈帧；目标可能已经退出、没有调试符号，或启动命令在 gdb 外立即结束。", [line for line in lines if "No stack" in line or "exited" in line][:3] or ["gdb 输出没有栈帧"], "确认二进制未 strip，目标仍在运行；启动模式可先在 gdb 外复现。"))
    metrics = [
        _metric("线程数", len(threads), "个", "gdb 抓取到的线程数量。"),
        _metric("栈帧", frames_total, "层", "所有线程的调用栈层数。"),
        _metric("信号", "SIGINT（采集结束）" if intentional_stop else (signal_name or "无"), "", "目标收到的崩溃/终止信号；采集结束触发的中断会单独标注。"),
    ]
    timeline = []
    for thread in threads[:20]:
        label = (primary(thread) or {}).get("function", "无栈")
        timeline.append({"t": thread["id"] * 30, "lane": "线程", "label": "线程 %s · %s" % (thread["id"], label), "kind": "signal" if signal_name else "ok", "dur": 0})
    tables = {"threads": [{"id": thread["id"], "name": thread["name"], "lwp": thread["lwp"], "top": (primary(thread) or {}).get("function", "无栈"), "frames": len(thread["frames"])} for thread in threads[:40]]}
    headline = "抓取 %d 个线程、%d 层调用栈" % (len(threads), frames_total)
    if signal_name and not intentional_stop:
        headline = "捕获 %s，" % signal_name + headline
    summary = _result(request, os.path.basename(job), headline, metrics, findings, _timeline(timeline), tables, _next_commands(request, os.path.basename(job)))
    summary["raw"] = {"gdb": "raw/gdb.txt"}
    summary["stoppedByLimit"] = run["stoppedByLimit"]
    summary["exitCode"] = run["exitCode"]
    summary["notes"] = ["gdb 会在命令结束后自动 detach；采样窗口是现场快照，不持续跟踪。", "启动模式下若程序没有退出，gdb 到时会被终止，目标进程可能一起结束。"]
    return summary
