"""Tool catalogue and request validation for rkperf.

Field metadata is intentionally UI-oriented: the panel renders labels, help
text and enum labels directly, while the CLI uses the same defaults and
validation through the runner.  No model is called anywhere in this file.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
from typing import Any, Dict, List, Optional, Sequence, Tuple

from rkperf_common import (
    DEFAULT_DURATION,
    MAX_DURATION,
    PRIVATE_TCPDUMP,
    find_interfaces,
    tool_version,
    which,
)


def _field(key: str, label: str, help_text: str, kind: str, default: Any, **extra: Any) -> Dict[str, Any]:
    item: Dict[str, Any] = {
        "key": key,
        "label": label,
        "help": help_text,
        "type": kind,
        "default": default,
        "advanced": bool(extra.pop("advanced", False)),
    }
    item.update(extra)
    return item


def _duration(default: int = DEFAULT_DURATION, help_text: str = "运行多久后自动停止；会先让工具刷新输出，再结束进程。") -> Dict[str, Any]:
    return _field("duration", "采样时长", help_text, "number", default, min=1, max=MAX_DURATION, unit="秒")


TOOL_SPECS: List[Dict[str, Any]] = [
    {
        "id": "strace",
        "name": "strace · 系统调用追踪",
        "shortName": "strace",
        "category": "系统行为",
        "description": "记录系统调用、参数、返回值和耗时。用来查错误码、文件/网络访问，以及进程在等什么。",
        "modes": ["attach", "launch"],
        "why": "进程报错、卡住，或怀疑文件/网络访问有问题时用。",
        "fields": [
            _field("syscalls", "追踪范围", "只记录某一类系统调用，能显著减少结果体积；默认记录全部。", "enum", "all", options=[
                {"value": "all", "label": "全部系统调用"},
                {"value": "network", "label": "网络（connect / recv / send）"},
                {"value": "file", "label": "文件（open / read / write）"},
                {"value": "process", "label": "进程（clone / exec / wait）"},
                {"value": "memory", "label": "内存（mmap / brk / mprotect）"},
                {"value": "ipc", "label": "进程间通信"},
                {"value": "signal", "label": "信号"},
            ]),
            _duration(),
            _field("followForks", "跟随子进程", "同时追踪 fork/clone 出来的子进程与线程；排查构建、Shell 脚本时建议开启。", "bool", True),
            _field("stringLen", "参数字符串长度", "每条记录最多保留多少个字符；太长会让结果变大。", "number", 256, min=32, max=4096, unit="字符", advanced=True),
            _field("slowMs", "慢调用阈值", "超过该耗时的系统调用会被单独标记。", "number", 20, min=1, max=5000, unit="ms", advanced=True),
        ],
    },
    {
        "id": "ltrace",
        "name": "ltrace · 库函数追踪",
        "shortName": "ltrace",
        "category": "用户态行为",
        "description": "记录动态库函数的调用顺序、参数和耗时。用来查库函数是否变慢或调用异常。",
        "modes": ["attach", "launch"],
        "why": "系统调用正常，但怀疑某个库函数慢或调用异常时用。",
        "fields": [
            _field("library", "限定库", "只追踪指定动态库，例如 libc.so.6；留空表示全部。", "string", ""),
            _duration(),
            _field("followForks", "跟随子进程", "是否同时追踪子进程。", "bool", True),
            _field("stringLen", "参数字符串长度", "每条记录最多保留多少个字符。", "number", 256, min=32, max=4096, unit="字符", advanced=True),
            _field("slowMs", "慢调用阈值", "超过该耗时的库调用会被标记。", "number", 10, min=1, max=5000, unit="ms", advanced=True),
        ],
    },
    {
        "id": "perf-stat",
        "name": "perf stat · 性能计数",
        "shortName": "perf stat",
        "category": "CPU 效率",
        "description": "统计 CPU 时间、周期、指令和上下文切换等事件。用 IPC 等指标判断计算效率。",
        "modes": ["attach", "launch"],
        "why": "判断程序是计算慢还是等待多，以及 IPC 是否异常时用。",
        "fields": [
            _field("events", "事件组合", "默认基础组合在 ROCK 5B+ 上最稳定；调度组合用于观察阻塞与切换。", "enum", "basic", options=[
                {"value": "basic", "label": "基础：task-clock / cycles / instructions"},
                {"value": "sched", "label": "调度：task-clock / 上下文切换 / 缺页"},
            ]),
            _duration(),
            _field("interval", "刷新间隔", "每隔多少秒输出一次阶段性统计；0 表示只在结束时输出。", "number", 0, min=0, max=60, unit="秒", advanced=True),
        ],
    },
    {
        "id": "perf-record",
        "name": "perf record · 采样剖析",
        "shortName": "perf record",
        "category": "CPU 热点",
        "description": "按频率采样调用栈，生成热点函数排行和火焰图。目标程序最好带 -g 编译。",
        "modes": ["attach", "launch"],
        "why": "想确认 CPU 时间花在哪个函数时用；目标最好带 -g 编译以保留符号。",
        "fields": [
            _field("event", "采样事件", "cycles 在 ROCK 5B+ 上实测可用；其他事件取决于内核与 PMU。", "enum", "cycles", options=[
                {"value": "cycles", "label": "CPU 周期（默认，较稳定）"},
                {"value": "instructions", "label": "执行指令数"},
                {"value": "branch-misses", "label": "分支预测失败"},
            ]),
            _duration(),
            _field("frequency", "采样频率", "每秒采样多少次；越高越细，但开销也越大。", "number", 99, min=1, max=999, unit="Hz"),
            _field("callGraph", "采集调用栈", "记录函数调用关系，用于火焰图；关闭后只能看到平面热点。", "bool", True),
            _field("topN", "热点数量", "结果中展示多少个热点符号。", "number", 20, min=5, max=100, unit="个", advanced=True),
        ],
    },
    {
        "id": "tcpdump",
        "name": "tcpdump · 网络抓包",
        "shortName": "tcpdump",
        "category": "网络行为",
        "description": "在指定网卡抓取报文并保存为 pcap，同时汇总会话、协议和异常标志。",
        "modes": ["capture"],
        "why": "接口通但业务失败，怀疑丢包、重传或 RST 时用。",
        "fields": [
            _field("interface", "网卡", "选择要抓包的接口；any 表示所有接口。", "enum", "any", options=[
                {"value": name, "label": name if name != "any" else "任意接口（any）"} for name in find_interfaces()
            ]),
            _field("filter", "BPF 过滤器", "例如 tcp port 443 或 host 192.168.50.2；留空表示全部报文。会先校验语法再运行。", "string", ""),
            _duration(10, "抓包持续多久后自动停止。"),
            _field("packetCount", "最多报文数", "达到数量后提前停止，避免 pcap 过大。", "number", 2000, min=1, max=200000, unit="个"),
            _field("snaplen", "抓取长度", "每个报文保留的字节数；只分析头部时 128 足够，分析载荷用 0（完整）。", "number", 128, min=64, max=262144, unit="字节", advanced=True),
        ],
    },
    {
        "id": "dmesg",
        "name": "dmesg · 内核日志",
        "shortName": "dmesg",
        "category": "系统事件",
        "description": "读取内核环形缓冲区，归类 OOM、I/O 错误、热降频、USB 复位等事件。",
        "modes": ["snapshot"],
        "why": "应用没有明显报错，但系统卡顿、掉盘或重启时用。",
        "fields": [
            _field("lines", "读取行数", "从最新日志向前读取多少行。", "number", 500, min=20, max=5000, unit="行"),
            _field("level", "级别", "只看错误、警告，或全部级别。", "enum", "all", options=[
                {"value": "all", "label": "全部级别"},
                {"value": "warn", "label": "警告与错误"},
                {"value": "err", "label": "仅错误"},
            ]),
            _field("grep", "关键词", "只保留包含该关键词的行，例如 usb、mmc、thermal；留空表示不过滤。", "string", ""),
        ],
    },
    {
        "id": "gdb",
        "name": "gdb · 调用栈诊断",
        "shortName": "gdb",
        "category": "崩溃与卡死",
        "description": "附加到进程或启动程序，读取线程、调用栈和寄存器，定位崩溃或卡死位置。",
        "modes": ["attach", "launch"],
        "why": "程序崩溃、卡死或死锁，需要看当前调用栈时用。",
        "fields": [
            _duration(10, "附加诊断会自动 detach；到时仍未结束会强制结束 gdb，并尽量恢复目标进程。"),
            _field("threads", "线程范围", "查看所有线程的调用栈，还是只看当前线程。", "enum", "all", options=[
                {"value": "all", "label": "所有线程"},
                {"value": "current", "label": "仅当前线程"},
            ]),
            _field("depth", "栈深度", "每个线程最多展开多少层调用栈。", "number", 20, min=3, max=100, unit="层"),
            _field("registers", "包含寄存器", "附带通用寄存器快照，便于分析崩溃现场；会增加结果体积。", "bool", True, advanced=True),
        ],
    },
]

TOOL_BY_ID = {tool["id"]: tool for tool in TOOL_SPECS}

TOOL_EXEC = {
    "strace": "strace",
    "ltrace": "ltrace",
    "perf-stat": "perf",
    "perf-record": "perf",
    "tcpdump": "tcpdump",
    "dmesg": "dmesg",
    "gdb": "gdb",
}


def _perf_event_paranoid() -> int:
    try:
        with open("/proc/sys/kernel/perf_event_paranoid", "r", encoding="utf-8") as handle:
            return int(handle.read().strip())
    except (OSError, ValueError):
        return 3


def _tcpdump_path() -> str:
    if os.path.isfile(PRIVATE_TCPDUMP) and os.access(PRIVATE_TCPDUMP, os.X_OK):
        return PRIVATE_TCPDUMP
    # Never fall back to the unprivileged system copy for capture.  The CLI
    # still reports the reason so the operator can run deploy.py.
    return ""


def capability(tool_id: str) -> Dict[str, Any]:
    tool = dict(TOOL_BY_ID[tool_id])
    command = TOOL_EXEC[tool_id]
    available = True
    reason = ""
    version = ""
    if tool_id == "tcpdump":
        path = _tcpdump_path()
        if not path:
            available = False
            reason = "尚未安装带 cap_net_raw 的私有 tcpdump 副本；部署面板时由 deploy.py 安装。"
        else:
            version = tool_version(path, ["--version"])
    else:
        path = which(command)
        if not path:
            available = False
            reason = "开发板上没有找到 %s。" % command
        else:
            version = tool_version(path, ["--version"] if tool_id != "gdb" else ["--version"])
            if tool_id in ("perf-stat", "perf-record") and _perf_event_paranoid() > 3:
                available = False
                reason = "perf_event_paranoid=%s，当前用户无法采集性能事件。" % _perf_event_paranoid()
            if tool_id == "perf-record" and os.path.exists("/sys/kernel/btf/vmlinux") is False:
                # Recording with hardware events still works on this BSP;
                # this is only a note for tracepoints/off-CPU analysis.
                pass
    tool["available"] = available
    tool["reason"] = reason
    tool["version"] = version
    tool["command"] = command
    tool["modes"] = tool["modes"]
    tool["modeLabels"] = {
        "attach": "附加到已有进程",
        "launch": "启动新进程跟随",
        "capture": "按接口抓包",
        "snapshot": "读取当前快照",
    }
    tool["fields"] = [dict(field) for field in tool["fields"]]
    return tool


def capabilities() -> Dict[str, Any]:
    tools = [capability(tool_id) for tool_id in [spec["id"] for spec in TOOL_SPECS]]
    return {
        "schema": "rkperf/capabilities/v1",
        "runnerVersion": "1.0.0",
        "tools": tools,
        "notSupported": [
            {"id": "valgrind", "name": "Valgrind", "label": "Valgrind", "reason": "当前 BSP 的 ld-linux 被 strip，valgrind 3.25.1 无法启动；本版本暂不开放。", "alternative": "先用 gdb 定位崩溃/卡死；需要 valgrind 时改用容器内的完整 glibc。"},
            {"id": "asan", "name": "AddressSanitizer", "label": "AddressSanitizer", "reason": "需要重新插桩编译目标程序；本版本暂不开放。", "alternative": "开发构建中加 -fsanitize=address -g 后直接运行，查看程序自身输出。"},
            {"id": "tsan", "name": "ThreadSanitizer", "label": "ThreadSanitizer", "reason": "需要重新插桩编译目标程序；本版本暂不开放。", "alternative": "开发构建中加 -fsanitize=thread -g，复现并发路径后查看报告。"},
        ],
        "limits": {
            "maxDurationSec": MAX_DURATION,
            "maxRawBytes": 64 * 1024 * 1024,
            "maxPcapBytes": 512 * 1024 * 1024,
            "retentionDays": 7,
            "retentionJobs": 50,
        },
    }


def _cast_field(field: Dict[str, Any], value: Any) -> Any:
    kind = field["type"]
    if kind == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.lower() in ("1", "true", "yes", "on")
        return bool(value)
    if kind == "number":
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError("配置项“%s”必须是数字" % field["label"])
        if number < field.get("min", -10**12) or number > field.get("max", 10**12):
            raise ValueError("配置项“%s”超出范围 %s..%s" % (field["label"], field.get("min"), field.get("max")))
        return int(number) if number.is_integer() else number
    if kind == "enum":
        allowed = {option["value"] for option in field.get("options", [])}
        if value not in allowed:
            raise ValueError("配置项“%s”的取值不受支持" % field["label"])
        return value
    text = str(value if value is not None else "")
    if len(text) > 2000:
        raise ValueError("配置项“%s”过长" % field["label"])
    return text


def normalize_request(body: Dict[str, Any]) -> Dict[str, Any]:
    tool_id = str(body.get("tool") or "").strip()
    if tool_id not in TOOL_BY_ID:
        raise ValueError("未知工具: %s" % (tool_id or "（空）"))
    spec = TOOL_BY_ID[tool_id]
    modes = spec["modes"]
    mode = str(body.get("mode") or modes[0]).strip()
    if mode not in modes:
        raise ValueError("工具 %s 不支持模式 %s" % (tool_id, mode))
    # Validate the target shape before options so the UI gets a precise error.
    pid: Optional[int] = None
    pid_start = ""
    command: List[str] = []
    if mode == "attach":
        if body.get("pid") in (None, ""):
            raise ValueError("附加模式需要选择一个正在运行的进程")
        from rkperf_common import validate_pid
        pid, pid_start = validate_pid(body.get("pid"))
    elif mode == "launch":
        from rkperf_common import split_command
        command = split_command(body.get("command"))
    options: Dict[str, Any] = {}
    incoming = body.get("options")
    if incoming is None:
        incoming = {}
    if not isinstance(incoming, dict):
        raise ValueError("配置项必须是对象")
    known = {field["key"]: field for field in spec["fields"]}
    unknown = sorted(set(incoming) - set(known))
    if unknown:
        raise ValueError("未知配置项: %s" % ", ".join(unknown))
    for key, field in known.items():
        value = incoming.get(key, field.get("default"))
        options[key] = _cast_field(field, value)
    if tool_id == "tcpdump":
        filter_text = str(options.get("filter") or "").strip()
        if filter_text:
            path = _tcpdump_path()
            if not path:
                raise ValueError("tcpdump 私有副本不可用，无法校验过滤器")
            import subprocess
            try:
                check = subprocess.run([path, "-d", filter_text], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
            except (OSError, subprocess.SubprocessError) as err:
                raise ValueError("过滤器校验失败: %s" % err)
            if check.returncode != 0:
                message = (check.stderr or b"").decode("utf-8", "replace").strip().splitlines()
                raise ValueError("过滤器语法不正确: %s" % (message[-1] if message else "tcpdump 拒绝该表达式"))
    return {
        "tool": tool_id,
        "mode": mode,
        "pid": pid,
        "pidStart": pid_start,
        "command": command,
        "commandText": shlex.join(command) if command else "",
        "options": options,
    }
