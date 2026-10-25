"""Offline regression tests; all temporary data remains under this project's .rkdev."""
import argparse
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

import client
import rkdev_common as common


class ClientTests(unittest.TestCase):
    def setUp(self):
        temporary = Path(__file__).parent / ".rkdev/tmp"
        client.ensure_dir(temporary)
        self.directory = tempfile.TemporaryDirectory(dir=temporary)
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.config = common.validate_config({"version": 1, "name": "client-test", "remote_dir": "/home/dev-lxh/workspace/client-test", "commands": {"build": ["true"], "test": ["true"], "run": []}})
        self.config_path = self.root / ".rkdev.json"
        self.config_path.write_text(json.dumps(self.config))
        args = client.parser().parse_args(["status", "--config", str(self.config_path)])
        self.client = client.Client(args)

    def write(self, relative, text="contents", root=None):
        path = (root or self.root) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def manifest(self):
        return self.client.local_manifest()

    def fake_remote(self, root):
        manifest = common.manifest(root, self.config["exclude"])
        return {"manifest": manifest, "digest": common.digest(manifest)}

    def test_parser_connection_arguments_before_and_after_command(self):
        args = client.parser().parse_args(["--host", "board-a", "--config", "a.json", "cycle", "--mode", "remote"])
        self.assertEqual((args.host, args.config, args.mode), ("board-a", "a.json", "remote"))
        args = client.parser().parse_args(["cycle", "--host", "board-b", "--config", "b.json"])
        self.assertEqual((args.host, args.config), ("board-b", "b.json"))

    def test_task_intent_selects_native_and_explicit_on_overrides_it(self):
        args = client.parser().parse_args(['cycle', '--config', str(self.config_path),
                                          '--intent', '性能分析与benchmark对比'])
        automatic = client.Client(args)
        self.assertFalse(common.execution_policy(automatic.config)['enabled'])
        args = client.parser().parse_args(['--sandbox', 'on', 'cycle', '--config',
                                          str(self.config_path), '--intent', 'benchmark'])
        explicit = client.Client(args)
        self.assertTrue(common.execution_policy(explicit.config)['enabled'])

    def test_saved_sandbox_policy_is_preserved_without_cli_override(self):
        configured = dict(self.config, sandbox='off')
        self.config_path.write_text(json.dumps(configured))
        args = client.parser().parse_args(['doctor', '--config', str(self.config_path)])
        self.assertFalse(common.execution_policy(client.Client(args).config)['enabled'])

    def test_fixed_board_ip_reuses_trusted_host_key_alias(self):
        self.assertNotIn("HostKeyAlias=rock5bplus.local", self.client.ssh())
        self.client.args.host = "192.168.50.100"
        command = self.client.ssh()
        self.assertIn("HostKeyAlias=rock5bplus.local", command)
        self.assertEqual(command[command.index("HostKeyAlias=rock5bplus.local") - 1], "-o")
        self.assertIn("StrictHostKeyChecking=yes", command)

    def test_custom_init_is_valid_and_never_replaces_existing_config(self):
        target = self.root / "new.json"
        args = client.parser().parse_args(["init", "--name", "new", "--config", str(target)])
        with mock.patch("builtins.print"):
            client.init_config(args)
        config = common.validate_config(json.loads(target.read_text()))
        self.assertIn("exit 2", config["commands"]["build"][0])
        with self.assertRaises(client.ClientError):
            client.init_config(args)

    def test_cpp_template_rejects_zero_registered_tests(self):
        target = self.root / "cpp.json"
        args = client.parser().parse_args(["init", "--name", "cpp", "--template", "cpp", "--config", str(target)])
        with mock.patch("builtins.print"):
            client.init_config(args)
        config = json.loads(target.read_text())
        self.assertIn("--no-tests=error", config["commands"]["test"][0])

    def test_oversized_request_is_rejected_before_remote_deployment(self):
        with mock.patch.object(client, "MAX_REQUEST", 16), mock.patch.object(self.client, "deploy") as deploy:
            with self.assertRaisesRegex(client.ClientError, "64 MiB"):
                self.client.call("manifest")
        deploy.assert_not_called()

    def test_atomic_state_uses_project_tmp(self):
        self.client.save_baseline({})
        self.assertEqual(self.client.baseline(), {})
        self.assertEqual(list(self.client.tmp.iterdir()), [])

    def test_remote_identity_mismatch_refuses_baseline(self):
        self.client.save_baseline({})
        self.client.args.host = "different"
        with self.assertRaises(client.ClientError):
            self.client.baseline()

    def test_symlink_workspace_is_refused(self):
        alternate = self.root / "other"
        alternate.mkdir()
        self.client.workspace.rename(self.root / "saved")
        self.client.workspace.symlink_to(alternate)
        with self.assertRaises(client.ClientError):
            client.Client(self.client.args)

    def test_push_initial_nonempty_remote_refuses_without_mutation(self):
        remote = self.root / ".rkdev/remote"
        remote.mkdir()
        self.write("remote.cpp", root=remote)
        with mock.patch.object(self.client, "call", return_value=self.fake_remote(remote)) as remote_call:
            with self.assertRaises(client.ClientError):
                self.client.push()
        self.assertEqual([call.args[0] for call in remote_call.call_args_list], ["manifest"])

    def test_push_refuses_remote_changes_after_baseline(self):
        self.client.save_baseline({})
        remote = self.root / ".rkdev/remote"
        remote.mkdir()
        self.write("x", root=remote)
        with mock.patch.object(self.client, "call", return_value=self.fake_remote(remote)):
            with self.assertRaises(client.ClientError):
                self.client.push()

    def test_push_sends_only_delta_and_updates_baseline(self):
        self.write("a.cpp", "a")
        local = self.manifest()
        def call(action, payload=None, archive=None, **kwargs):
            if action == "manifest":
                return {"manifest": {}, "digest": common.digest({})}
            self.assertEqual(action, "push")
            self.assertEqual(payload["manifest"], local)
            self.assertEqual(payload["delete"], [])
            with tarfile.open(archive) as source:
                self.assertEqual(sorted(source.getnames()), sorted(local))
            return {"manifest": local, "digest": common.digest(local)}
        with mock.patch.object(self.client, "call", side_effect=call):
            result = self.client.push()
        self.assertEqual(result["uploaded"], len(local))
        self.assertEqual(self.client.baseline(), local)

    def test_remote_manifest_checksum_mismatch_is_rejected(self):
        with mock.patch.object(self.client, "call", return_value={"manifest": {}, "digest": "wrong"}):
            with self.assertRaises(client.ClientError):
                self.client.remote_manifest()

    def test_three_way_pull_keeps_independent_local_change(self):
        baseline = {"a": {"sha256": "old"}, "b": {"sha256": "old"}}
        local = {"a": {"sha256": "local"}, "b": baseline["b"]}
        remote = {"a": baseline["a"], "b": {"sha256": "remote"}}
        self.assertEqual(client.sync_plan(local, remote, baseline), (["b"], []))

    def test_three_way_pull_rejects_edit_edit_and_delete_edit(self):
        for local, remote in (({"a": "local"}, {"a": "remote"}), ({}, {"a": "remote"})):
            with self.subTest(local=local):
                with self.assertRaises(client.ClientError):
                    client.sync_plan(local, remote, {"a": "base"})

    def test_initial_pull_imports_disjoint_and_rejects_overlapping_files(self):
        self.assertEqual(client.sync_plan({"local": "a"}, {"remote": "b"}, {}), (["remote"], []))
        with self.assertRaises(client.ClientError):
            client.sync_plan({"a": "local"}, {"a": "remote"}, {})

    def test_pull_reports_unverified_local_merge_and_matching_source(self):
        self.write("a.cpp", "base-a")
        self.write("b.cpp", "base-b")
        self.client.save_baseline(self.manifest())
        remote = self.root / ".rkdev/remote"
        self.write("a.cpp", "base-a", remote)
        self.write("b.cpp", "remote-b", remote)
        self.write(".rkdev.json", self.config_path.read_text(), remote)
        remote_result = self.fake_remote(remote)
        self.write("a.cpp", "local-a")
        def call(action, payload=None, output=None, **kwargs):
            if action == "manifest":
                return remote_result
            self.assertEqual(action, "export")
            with tarfile.open(fileobj=output, mode="w") as archive:
                for name in remote_result["manifest"]:
                    archive.add(remote / name, arcname=name, recursive=False)
        with mock.patch.object(self.client, "call", side_effect=call):
            merged = self.client.pull()
            self.assertFalse(merged["matches_remote"])
            self.assertEqual(merged["local_digest"], common.digest(self.manifest()))
            self.assertEqual((self.root / "a.cpp").read_text(), "local-a")
            self.assertEqual((self.root / "b.cpp").read_text(), "remote-b")
            self.write("a.cpp", "base-a")
            matching = self.client.pull()
            self.assertTrue(matching["matches_remote"])
            self.assertEqual(matching["local_digest"], remote_result["digest"])

    def prepare_apply(self, old_files, new_files):
        for name, contents in old_files.items():
            self.write(name, contents)
        local = self.manifest()
        stage = self.root / ".rkdev/stage"
        stage.mkdir()
        for name, contents in new_files.items():
            self.write(name, contents, stage)
        # Keep the config the same so it is not an unrelated deletion.
        self.write(".rkdev.json", self.config_path.read_text(), stage)
        remote = common.manifest(stage, self.config["exclude"])
        writes, deletes = client.sync_plan(local, remote, local)
        return stage, local, remote, writes, deletes

    def apply(self, values):
        stage, local, remote, writes, deletes = values
        self.client.apply_pull(stage, self.root / ".rkdev/backup", local, remote, writes, deletes)

    def test_apply_pull_file_to_directory(self):
        values = self.prepare_apply({"node": "old"}, {"node/new.cpp": "new"})
        self.apply(values)
        self.assertEqual((self.root / "node/new.cpp").read_text(), "new")

    def test_apply_pull_directory_to_file(self):
        values = self.prepare_apply({"node/old.cpp": "old"}, {"node": "new"})
        self.apply(values)
        self.assertEqual((self.root / "node").read_text(), "new")

    def test_apply_pull_refuses_to_remove_excluded_local_data(self):
        values = self.prepare_apply({"node/old.cpp": "old"}, {"node": "new"})
        self.write("node/.secrets/password", "keep")
        before = self.manifest()
        with self.assertRaises(client.ClientError):
            self.apply(values)
        self.assertEqual(self.manifest(), before)
        self.assertEqual((self.root / "node/.secrets/password").read_text(), "keep")

    def test_apply_pull_rolls_back_midway_failure(self):
        values = self.prepare_apply({"a.cpp": "old-a", "b.cpp": "old-b", "removed.cpp": "old-r"}, {"a.cpp": "new-a", "b.cpp": "new-b"})
        before = self.manifest()
        real_replace = client.os.replace
        calls = 0
        def replace(source, target):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("simulated disk error")
            return real_replace(source, target)
        with mock.patch.object(client.os, "replace", side_effect=replace):
            with self.assertRaises(OSError):
                self.apply(values)
        self.assertEqual(self.manifest(), before)

    def test_apply_pull_rolls_back_file_directory_conversion(self):
        values = self.prepare_apply({"node": "old"}, {"node/a": "a", "node/b": "b"})
        before = self.manifest()
        real_replace = client.os.replace
        calls = 0
        def replace(source, target):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("simulated disk error")
            return real_replace(source, target)
        with mock.patch.object(client.os, "replace", side_effect=replace):
            with self.assertRaises(OSError):
                self.apply(values)
        self.assertEqual(self.manifest(), before)

    def archive(self, name, kind="file"):
        path = self.root / ".rkdev/archive.tar"
        with tarfile.open(path, "w") as output:
            member = tarfile.TarInfo(name)
            if kind == "symlink":
                member.type = tarfile.SYMTYPE
                member.linkname = "/etc/passwd"
                output.addfile(member)
            elif kind == "hardlink":
                member.type = tarfile.LNKTYPE
                member.linkname = "safe"
                output.addfile(member)
            else:
                member.size = 4
                output.addfile(member, io.BytesIO(b"safe"))
        return path

    def test_archive_rejects_traversal_absolute_and_links(self):
        for name, kind in (("../escape", "file"), ("/escape", "file"), ("safe", "symlink"), ("safe", "hardlink")):
            with self.subTest(name=name, kind=kind):
                with self.assertRaises((ValueError, client.ClientError)):
                    client.extract_archive(self.archive(name, kind), self.root / ".rkdev/extract")

    def test_archive_refuses_existing_symlink_parent(self):
        target = self.root / ".rkdev/extract"
        target.mkdir()
        (target / "parent").symlink_to(self.root)
        with self.assertRaises(ValueError):
            client.extract_archive(self.archive("parent/escape"), target)

    def test_artifact_digest_and_extra_checksum_manifest(self):
        collected = self.root / ".rkdev/collected"
        artifact = self.write("artifacts/build/app", "binary", collected)
        entry = {"path": "artifacts/build/app", "size": 6, "sha256": client.file_sha(artifact)}
        self.write("result.json", json.dumps({"run_id": "abc", "status": "passed", "artifacts": [entry]}), collected)
        self.write("artifacts/sha256", entry["sha256"] + "  build/app\n", collected)
        self.assertEqual(client.verify_collected(collected)["status"], "passed")
        artifact.write_text("corrupt")
        with self.assertRaises(client.ClientError):
            client.verify_collected(collected)

    def test_checksum_metadata_cannot_hide_an_unlisted_artifact(self):
        collected = self.root / ".rkdev/collected"
        self.write("result.json", json.dumps({"artifacts": []}), collected)
        self.write("artifacts/extra", "unexpected", collected)
        with self.assertRaises(client.ClientError):
            client.verify_collected(collected)

    def test_timeout_status_ends_waiting(self):
        with mock.patch.object(self.client, "call", return_value={"status": "timeout"}), mock.patch.object(client.time, "sleep") as sleep:
            self.assertEqual(self.client.wait("abc")["status"], "timeout")
        sleep.assert_not_called()

    def test_git_missing_is_nonfatal(self):
        with mock.patch.object(client.subprocess, "run", side_effect=FileNotFoundError):
            self.assertIsNone(self.client.git_source()["commit"])

    def test_git_parent_repository_is_not_reported_as_project(self):
        proc = subprocess.CompletedProcess([], 0, stdout=str(self.root.parent).encode())
        with mock.patch.object(client.subprocess, "run", return_value=proc) as run:
            self.assertIsNone(self.client.git_source()["commit"])
        self.assertEqual(run.call_count, 1)

    def test_start_binds_the_remote_source_digest(self):
        def call(action, payload=None):
            self.assertEqual(action, "start")
            self.assertEqual(payload["expected_digest"], "remote-digest")
            return {"run_id": "abc", "status": "queued"}
        with mock.patch.object(self.client, "remote_manifest", return_value={"digest": "remote-digest"}) as manifest, mock.patch.object(self.client, "call", side_effect=call):
            self.client.start(["build"])
        manifest.assert_called_once()

    def test_start_preserves_explicit_push_digest(self):
        with mock.patch.object(self.client, "remote_manifest") as manifest, mock.patch.object(self.client, "call", return_value={"run_id": "abc", "status": "queued"}) as call:
            self.client.start(["build"], expected_digest="pushed-digest")
        manifest.assert_not_called()
        self.assertEqual(call.call_args.args[1]["expected_digest"], "pushed-digest")

    def test_failed_cycle_also_collects_and_returns_nonzero(self):
        with mock.patch.object(client, "Client", return_value=self.client), mock.patch.object(self.client, "push", return_value={"ok": True, "digest": "expected"}), mock.patch.object(self.client, "start", return_value={"run_id": "abc", "status": "queued"}), mock.patch.object(self.client, "wait", return_value={"status": "failed"}), mock.patch.object(self.client, "collect", return_value={"status": "failed"}) as collect, mock.patch("builtins.print"):
            self.assertEqual(client.main(["cycle", "--config", str(self.config_path)]), 1)
        collect.assert_called_once_with("abc")

    def test_failed_status_with_error_reaches_wait_and_collect_over_real_subprocess(self):
        result = {"run_id": "abc", "status": "failed", "error": "build failed", "artifacts": []}
        bundle = self.root / ".rkdev/failure.tar"
        with tarfile.open(bundle, "w") as output:
            contents = json.dumps(result).encode()
            member = tarfile.TarInfo("result.json")
            member.size = len(contents)
            output.addfile(member, io.BytesIO(contents))
        script = self.write(".rkdev/fake_transport.py", "import json, pathlib, sys\nrequest=json.loads(sys.stdin.buffer.readline())\naction=sys.argv[-1].split()[-1]\nif action == 'status': print(" + repr(json.dumps(result)) + ")\nelif action == 'collect': sys.stdout.buffer.write(pathlib.Path(" + repr(str(bundle)) + ").read_bytes())\nelse: raise SystemExit(3)\n")
        self.client.agent = "/fake/agent.py"
        with mock.patch.object(self.client, "ssh", return_value=[sys.executable, str(script)]), mock.patch.object(client, "Client", return_value=self.client), mock.patch.object(self.client, "start", return_value={"run_id": "abc", "status": "queued"}), mock.patch("builtins.print"):
            self.assertEqual(client.main(["cycle", "--mode", "remote", "--config", str(self.config_path)]), 1)
        stored = json.loads((self.client.workspace / "runs/abc/result.json").read_text())
        self.assertEqual(stored["error"], "build failed")

    def test_bootstrap_requires_board_home_and_uses_null_delimiter(self):
        self.assertIn("home != pathlib.Path('/home/dev-lxh')", client.BOOTSTRAP)
        self.assertIn("agent+bytes([0])+common", client.BOOTSTRAP)
        compile(client.BOOTSTRAP, "bootstrap", "exec")


if __name__ == "__main__":
    unittest.main()
