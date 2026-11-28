#!/usr/bin/env python3
"""Unit tests for the portable rkperf runner logic.

These tests do not run strace/perf/gdb.  They cover the schema, request
validation and path guards that both the CLI and the panel rely on.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

RUNNER = Path(__file__).resolve().parent / "runner"
sys.path.insert(0, str(RUNNER))

import rkperf_common  # noqa: E402
import rkperf_schema  # noqa: E402


class SchemaTests(unittest.TestCase):
    def test_capabilities_cover_all_supported_tools(self):
        caps = rkperf_schema.capabilities()
        ids = [tool["id"] for tool in caps["tools"]]
        self.assertEqual(ids, ["strace", "ltrace", "perf-stat", "perf-record", "tcpdump", "dmesg", "gdb"])
        self.assertEqual(caps["schema"], "rkperf/capabilities/v1")
        self.assertEqual(len(caps["notSupported"]), 3)
        for item in caps["notSupported"]:
            self.assertTrue(item["name"])
            self.assertTrue(item["reason"])
            self.assertTrue(item["alternative"])
        for tool in caps["tools"]:
            self.assertIn("modeLabels", tool)
            self.assertTrue(tool["fields"])
            self.assertTrue(tool["modes"])

    def test_launch_request_uses_defaults_and_keeps_quotes(self):
        request = rkperf_schema.normalize_request({
            "tool": "strace",
            "mode": "launch",
            "command": "./demo --name 'two words'",
            "options": {"duration": 5, "followForks": False},
        })
        self.assertEqual(request["command"], ["./demo", "--name", "two words"])
        self.assertEqual(request["commandText"], "./demo --name 'two words'")
        self.assertEqual(request["options"]["duration"], 5)
        self.assertFalse(request["options"]["followForks"])
        self.assertIsNone(request["pid"])

    def test_attach_requires_pid(self):
        with self.assertRaisesRegex(ValueError, "进程"):
            rkperf_schema.normalize_request({"tool": "strace", "mode": "attach"})

    def test_rejects_unknown_tool_mode_and_option(self):
        with self.assertRaises(ValueError):
            rkperf_schema.normalize_request({"tool": "valgrind", "mode": "attach"})
        with self.assertRaises(ValueError):
            rkperf_schema.normalize_request({"tool": "dmesg", "mode": "attach"})
        with self.assertRaisesRegex(ValueError, "未知配置项"):
            rkperf_schema.normalize_request({
                "tool": "strace", "mode": "launch", "command": "./demo",
                "options": {"notAField": True},
            })

    def test_rejects_bad_option_types_and_ranges(self):
        with self.assertRaisesRegex(ValueError, "数字"):
            rkperf_schema.normalize_request({
                "tool": "dmesg", "mode": "snapshot", "options": {"lines": "很多"},
            })
        with self.assertRaisesRegex(ValueError, "超出范围"):
            rkperf_schema.normalize_request({
                "tool": "dmesg", "mode": "snapshot", "options": {"lines": 999999},
            })
        with self.assertRaisesRegex(ValueError, "取值"):
            rkperf_schema.normalize_request({
                "tool": "dmesg", "mode": "snapshot", "options": {"level": "verbose"},
            })

    def test_capture_and_snapshot_modes(self):
        dmesg = rkperf_schema.normalize_request({"tool": "dmesg", "mode": "snapshot"})
        self.assertEqual(dmesg["mode"], "snapshot")
        self.assertEqual(dmesg["options"]["lines"], 500)
        # tcpdump is unavailable on macOS CI, but mode/target validation must
        # still happen before the private binary check.
        with self.assertRaises(ValueError):
            rkperf_schema.normalize_request({"tool": "tcpdump", "mode": "attach"})


class PathTests(unittest.TestCase):
    def test_job_dir_rejects_traversal(self):
        for bad in ("../escape", "a/b", "", "x" * 81):
            with self.assertRaises(ValueError):
                rkperf_common.job_dir(bad)

    def test_job_dir_stays_under_state_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = rkperf_common.JOBS
            rkperf_common.JOBS = tmp
            try:
                path = rkperf_common.job_dir("job-1")
                self.assertEqual(os.path.dirname(path), os.path.realpath(tmp))
            finally:
                rkperf_common.JOBS = old

    def test_artifact_path_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "worker.log").write_text("ok", encoding="utf-8")
            self.assertTrue(rkperf_common.artifact_path(tmp, "worker.log").endswith("worker.log"))
            for bad in ("../worker.log", "/etc/passwd", "a/../../x", ""):
                with self.assertRaises(ValueError):
                    rkperf_common.artifact_path(tmp, bad)
            with self.assertRaises(ValueError):
                rkperf_common.artifact_path(tmp, "missing.log")

    def test_split_command_rejects_unbalanced_quotes(self):
        with self.assertRaisesRegex(ValueError, "引号"):
            rkperf_common.split_command("./demo 'unterminated")


if __name__ == "__main__":
    unittest.main()


class PresentationTests(unittest.TestCase):
    def test_duration_and_percent_are_not_rounded_to_zero(self):
        import rkperf_tools
        self.assertEqual(rkperf_tools._fmt_ms(2.45), "2.45 毫秒")
        self.assertEqual(rkperf_tools._fmt_ms(1250.0), "1.25 秒")
        self.assertEqual(rkperf_tools._fmt_pct(0.08), "<0.1%")
        self.assertEqual(rkperf_tools._fmt_pct(0.8), "0.8%")

    def test_next_target_keeps_flags_before_separator(self):
        import rkperf_tools
        attach = {"mode": "attach", "pid": 1234, "commandText": ""}
        launch = {"mode": "launch", "commandText": "/bin/demo --name 'two words'"}
        self.assertEqual(rkperf_tools._next_target(attach, 10), "--pid 1234 --duration 10")
        self.assertEqual(rkperf_tools._next_target(launch, 10), "--duration 10 -- /bin/demo --name 'two words'")

    def test_artifact_labels_are_human_readable(self):
        self.assertEqual(rkperf_common.artifact_label("raw/perf-stat.stderr.txt"), "perf stat 原始输出")
        self.assertEqual(rkperf_common.artifact_label("raw/tcpdump.pcap"), "网络抓包")
        self.assertEqual(rkperf_common.artifact_label("raw/other.txt"), "原始证据")

    def test_tcpdump_vv_multiline_packet_is_one_record(self):
        import rkperf_tools
        sample = """1700000000.000000 IP (tos 0x0, ttl 64, id 1, offset 0, flags [DF], proto TCP (6), length 60)
    10.0.0.1.12345 > 10.0.0.2.443: Flags [S], cksum 0x0000, seq 100, win 1000, length 0
1700000000.100000 IP (tos 0x0, ttl 64, id 2, offset 0, flags [DF], proto TCP (6), length 52)
    10.0.0.2.443 > 10.0.0.1.12345: Flags [S.], cksum 0x0000, seq 200, ack 101, win 65535, length 0
"""
        with tempfile.TemporaryDirectory() as tmp:
            pcap = Path(tmp, "capture.pcap")
            pcap.write_bytes(b"not-a-real-pcap-but-nonempty")
            fake = Path(tmp, "tcpdump")
            fake.write_text("#!/bin/sh\ncat <<'EOF'\n" + sample + "EOF\n", encoding="utf-8")
            fake.chmod(0o755)
            old = rkperf_tools.PRIVATE_TCPDUMP
            rkperf_tools.PRIVATE_TCPDUMP = str(fake)
            try:
                request = {"tool": "tcpdump", "mode": "capture", "options": {}}
                result = rkperf_tools._parse_tcpdump(
                    tmp, request, {"stoppedByLimit": False, "exitCode": 0},
                    str(pcap), str(Path(tmp, "stderr.txt")),
                )
            finally:
                rkperf_tools.PRIVATE_TCPDUMP = old
        metrics = {item["label"]: item["value"] for item in result["metrics"]}
        self.assertEqual(metrics["报文数"], 2)
        self.assertEqual(metrics["会话数"], 2)
        self.assertEqual(len(result["tables"]["conversations"]), 2)
        self.assertNotIn("其他 / 非 IP 报文", str(result["tables"]))


class BucketCallsTest(unittest.TestCase):
    def test_bucket_calls_aggregates_dense_stream(self):
        from rkperf_tools import _bucket_calls
        events = [
            {"t": 0, "kind": "ok", "dur": 0.1},
            {"t": 50, "kind": "slow", "dur": 25.0},
            {"t": 130, "kind": "error", "dur": 2.0},
            {"t": 160, "kind": "ok", "dur": 0.2},
        ]
        buckets = _bucket_calls(events * 30, 100, "系统调用")
        self.assertEqual(len(buckets), 2)
        self.assertEqual(buckets[0]["label"], "60 次调用，30 次慢调用")
        self.assertEqual(buckets[1]["label"], "60 次调用，30 次错误")
        self.assertEqual(buckets[0]["dur"], 100)
