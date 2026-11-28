"""Protocol and lifecycle tests; command tests mock Linux bwrap on macOS.

Actual mount isolation is verified separately by `doctor` on the Linux board.
"""
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import threading
import time
import unittest
from unittest import mock

import agent
import rkdev_common as common


class AgentTests(unittest.TestCase):
    def setUp(self):
        test_tmp = Path(__file__).resolve().parent.parent / '.build/tmp'
        test_tmp.mkdir(parents=True, exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(prefix='rkdev-agent-test-', dir=test_tmp)
        self.home = Path(self.temporary.name)
        self.patches = [mock.patch.object(agent, 'HOME', self.home),
                        mock.patch.object(agent, 'TMP', self.home / 'tmp'),
                        mock.patch.object(agent, 'STATE', self.home / '.local/state/rkdev'),
                        mock.patch.object(common, 'BOARD_HOME', self.home),
                        mock.patch.object(agent, 'ensure_storage')]
        for patch in self.patches:
            patch.start()
        self.config = common.validate_config({'version': 1, 'name': 'demo',
            'remote_dir': str(self.home / 'workspace/demo'),
            'commands': {'build': ['true'], 'test': ['true']}, 'timeout': 5})
        self.source = Path(self.config['remote_dir'])
        self.source.mkdir(parents=True)
        (self.source / 'main.txt').write_text('old source\n')

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        self.temporary.cleanup()

    def archive(self, files, link=None):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode='w') as archive:
            for name, content in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(content)
                info.mode = 0o644
                archive.addfile(info, io.BytesIO(content))
            if link:
                info = tarfile.TarInfo(link[0])
                info.type = tarfile.SYMTYPE
                info.linkname = link[1]
                archive.addfile(info)
        buffer.seek(0)
        return buffer

    def proposed(self, files):
        with tempfile.TemporaryDirectory(dir=self.home) as temporary_name:
            root = Path(temporary_name)
            for name, value in files.items():
                destination = root / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(value)
                destination.chmod(0o644)
            return common.manifest(root)

    def push_request(self, proposed, delete=()):
        return {'config': self.config, 'expected_digest': common.digest(agent.source_manifest(self.config)),
                'manifest': proposed, 'delete': list(delete)}

    def prepare_worker(self, commands=None, timeout=5, artifacts=(), sandbox='auto', intent='', env=None):
        config = dict(self.config)
        config.update(commands=commands or self.config['commands'], timeout=timeout,
                      artifacts=list(artifacts), sandbox=sandbox, intent=intent, env=env or {})
        run = agent.mkdir(agent.run_path(config, 'test_run'))
        request = {'config': config, 'stages': ['build', 'test'], 'source': {'commit': 'abc'},
                   'expected_digest': common.digest(agent.source_manifest(config))}
        agent.atomic_json(run / 'request.json', request)
        agent.atomic_json(run / 'result.json', {'run_id': run.name, 'status': 'queued',
                         'stages': [], 'artifacts': [], 'exit_code': None})
        (run / 'task.log').touch()
        (run / 'worker.log').touch()
        fd = os.open(run / 'lock', os.O_CREAT | os.O_RDWR, 0o600)
        return config, run, fd

    def run_worker(self, config, run, fd):
        with mock.patch.object(agent, 'sandbox_command',
                               side_effect=lambda command, work, empty, env=None: ['/bin/sh', '-c', command]), \
                mock.patch.object(agent, 'inspect_environment', return_value={'tools': {}, 'board': {}}), \
                mock.patch.object(agent, 'launcher_environment', return_value=os.environ.copy()):
            agent.worker(run, fd)
        return agent.read_json(run / 'result.json')

    def test_push_delta_preserves_git_and_has_exact_manifest(self):
        (self.source / '.git').mkdir()
        (self.source / '.git/config').write_text('private repository metadata')
        files = {'main.txt': b'new source\n', 'nested/new.txt': b'created\n'}
        proposed = self.proposed(files)
        result = agent.push(self.push_request(proposed), self.archive(files))
        self.assertEqual(result['manifest'], proposed)
        self.assertEqual((self.source / 'main.txt').read_bytes(), files['main.txt'])
        self.assertTrue((self.source / '.git/config').exists())

    def test_stale_push_refuses_before_writing(self):
        request = self.push_request(self.proposed({'main.txt': b'new'}))
        (self.source / 'main.txt').write_text('concurrent change')
        with self.assertRaisesRegex(ValueError, '已变化'):
            agent.push(request, self.archive({'main.txt': b'new'}))
        self.assertEqual((self.source / 'main.txt').read_text(), 'concurrent change')

    def test_delete_must_be_declared_and_cannot_delete_unknown(self):
        with self.assertRaisesRegex(ValueError, 'delete'):
            agent.push(self.push_request({}), self.archive({}))
        result = agent.push(self.push_request({}, ['main.txt']), self.archive({}))
        self.assertEqual(result['manifest'], {})
        self.assertFalse((self.source / 'main.txt').exists())

    def test_tar_traversal_links_duplicates_and_bad_hash_rejected(self):
        proposed = self.proposed({'main.txt': b'new'})
        archives = [self.archive({'../escape': b'new'}),
                    self.archive({}, ('main.txt', '/etc/passwd')),
                    self.archive({'main.txt': b'bad'})]
        duplicate = self.archive({'main.txt': b'new'})
        # Concatenated tar entries with the same name must fail, before source writes.
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode='w') as archive:
            for unused in range(2):
                info = tarfile.TarInfo('main.txt'); info.size = 3
                archive.addfile(info, io.BytesIO(b'new'))
        output.seek(0)
        archives.append(output)
        for archive in archives:
            with self.subTest(archive=archive), self.assertRaises(ValueError):
                agent.push(self.push_request(proposed), archive)
            self.assertEqual((self.source / 'main.txt').read_text(), 'old source\n')
        self.assertFalse((self.home / 'escape').exists())

    def test_source_symlink_rejected(self):
        (self.source / 'linked').symlink_to('/etc/passwd')
        with self.assertRaisesRegex(ValueError, 'symlink'):
            agent.source_manifest(self.config)

    def test_destination_parent_symlink_rejected(self):
        outside = self.home / 'other'; outside.mkdir()
        (self.source / 'nested').symlink_to(outside)
        with self.assertRaises(ValueError):
            agent.push(self.push_request(self.proposed({'nested/file': b'bad'})),
                       self.archive({'nested/file': b'bad'}))
        self.assertFalse((outside / 'file').exists())

    def test_concurrent_project_operation_refused(self):
        with agent.lock_project(self.config):
            with self.assertRaisesRegex(ValueError, '正有'):
                with agent.lock_project(self.config):
                    self.fail('second project lock acquired')

    def test_worker_uses_snapshot_and_collects_verified_artifact(self):
        config, run, fd = self.prepare_worker(
            {'build': ['mkdir -p build; printf executable > build/app; printf changed > main.txt'],
             'test': ['test "$(cat build/app)" = executable'], 'run': []}, artifacts=['build/app'])
        result = self.run_worker(config, run, fd)
        self.assertEqual(result['status'], 'passed')
        self.assertEqual((self.source / 'main.txt').read_text(), 'old source\n')
        self.assertEqual(result['artifacts'][0]['path'], 'artifacts/build/app')
        output = io.BytesIO()
        agent.collect({'config': config, 'run_id': run.name}, output)
        output.seek(0)
        with tarfile.open(fileobj=output) as archive:
            self.assertIn('artifacts/build/app', archive.getnames())
            self.assertNotIn('work/main.txt', archive.getnames())
        (run / 'artifacts/build/app').write_text('tampered')
        with self.assertRaisesRegex(ValueError, '变化'):
            agent.collect({'config': config, 'run_id': run.name}, io.BytesIO())

    def test_worker_preserves_original_failure_code_and_skips_test(self):
        config, run, fd = self.prepare_worker({'build': ['printf error; exit 17'],
                                              'test': ['touch should-not-exist'], 'run': []})
        result = self.run_worker(config, run, fd)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['exit_code'], 17)
        self.assertEqual(len(result['stages']), 1)
        self.assertFalse((run / 'work/should-not-exist').exists())
        self.assertIn('error', (run / 'task.log').read_text())

    def test_timeout_kills_process_and_records_timeout(self):
        config, run, fd = self.prepare_worker({'build': ['sleep 30'], 'test': ['true'], 'run': []}, timeout=1)
        started = time.monotonic()
        result = self.run_worker(config, run, fd)
        self.assertEqual(result['status'], 'timeout')
        self.assertLess(time.monotonic() - started, 5)
        self.assertIsInstance(result['exit_code'], int)
        self.assertNotEqual(result['exit_code'], 0)

    def test_cancel_running_worker(self):
        config, run, fd = self.prepare_worker({'build': ['sleep 30'], 'test': ['true'], 'run': []})
        def request_cancel():
            time.sleep(0.3)
            agent.cancel({'config': config, 'run_id': run.name})
        thread = threading.Thread(target=request_cancel)
        thread.start()
        result = self.run_worker(config, run, fd)
        thread.join()
        self.assertEqual(result['status'], 'cancelled')
        self.assertTrue((run / 'cancel').exists())

    def test_artifact_symlink_escape_fails(self):
        config, run, fd = self.prepare_worker(
            {'build': ['mkdir -p build; ln -s /etc/passwd build/out'], 'test': ['true'], 'run': []},
            artifacts=['build/out'])
        result = self.run_worker(config, run, fd)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('symlink', result['error'])
        self.assertEqual(result['artifacts'], [])

    def test_export_requires_current_manifest(self):
        before = agent.source_manifest(self.config)
        output = io.BytesIO()
        agent.export({'config': self.config, 'expected_digest': common.digest(before)}, output)
        output.seek(0)
        with tarfile.open(fileobj=output) as archive:
            self.assertEqual(archive.getnames(), ['main.txt'])
        with self.assertRaisesRegex(ValueError, '变化'):
            agent.export({'config': self.config, 'expected_digest': 'wrong'}, io.BytesIO())

    def test_sandbox_arguments_include_home_only_write_and_socket_masks(self):
        with mock.patch.object(agent.shutil, 'which', return_value='/usr/bin/bwrap'):
            arguments = agent.sandbox_command('true', self.source, self.home / 'tmp/empty')
        self.assertEqual(arguments[1:7], ['--ro-bind', '/', '/', '--bind', str(self.home), str(self.home)])
        self.assertIn('--unshare-pid', arguments)
        self.assertIn('--die-with-parent', arguments)
        self.assertIn('/run', arguments)
        self.assertIn('/tmp', arguments)
        self.assertIn('--new-session', arguments)
        self.assertIn('--dev', arguments)
        self.assertIn('--remount-ro', arguments)
        self.assertIn('/dev/shm', arguments)

    def test_runtime_resolver_is_preserved_without_populating_empty_mask(self):
        resolver = mock.Mock()
        resolver.resolve.return_value = Path('/run/systemd/resolve/resolv.conf')
        resolver.is_file.return_value = True
        resolver.read_bytes.return_value = b'nameserver 192.0.2.1\n'
        task_tmp = agent.mkdir(self.home / 'tmp/task')
        empty = agent.empty_mask()
        with mock.patch.object(agent, 'RESOLV_CONF', resolver), \
                mock.patch.object(agent.shutil, 'which', return_value='/usr/bin/bwrap'):
            arguments = agent.sandbox_command('true', self.source, empty, {'TMPDIR': str(task_tmp)})
        run_index = arguments.index('/run')
        run_mask = Path(arguments[run_index - 1])
        self.assertEqual(arguments[run_index - 2], '--ro-bind')
        self.assertTrue(run_mask.is_relative_to(task_tmp))
        mirrored = run_mask / 'systemd/resolve/resolv.conf'
        self.assertEqual(mirrored.read_bytes(), b'nameserver 192.0.2.1\n')
        self.assertEqual(mirrored.stat().st_mode & 0o777, 0o400)
        self.assertEqual([p.relative_to(run_mask).as_posix() for p in run_mask.rglob('*') if p.is_file()],
                         ['systemd/resolve/resolv.conf'])
        self.assertEqual(list(empty.iterdir()), [])
        self.assertEqual(agent.empty_mask(), empty)
        for path in ('/tmp', '/dev/shm'):
            index = arguments.index(path)
            self.assertEqual(arguments[index - 2:index + 1], ['--ro-bind', str(empty), path])

    def test_runtime_resolver_cache_reuses_content_and_isolates_updates(self):
        resolver = mock.Mock()
        resolver.resolve.return_value = Path('/run/systemd/resolve/resolv.conf')
        resolver.is_file.return_value = True
        resolver.read_bytes.side_effect = [b'nameserver 192.0.2.1\n', b'nameserver 192.0.2.1\n',
                                           b'nameserver 192.0.2.2\n']
        empty = agent.empty_mask()
        with mock.patch.object(agent, 'RESOLV_CONF', resolver):
            first = agent.runtime_mask(empty)
            repeated = agent.runtime_mask(empty)
            changed = agent.runtime_mask(empty)
        self.assertEqual(first, repeated)
        self.assertNotEqual(first, changed)
        self.assertEqual((first / 'systemd/resolve/resolv.conf').read_bytes(), b'nameserver 192.0.2.1\n')
        self.assertEqual((changed / 'systemd/resolve/resolv.conf').read_bytes(), b'nameserver 192.0.2.2\n')
        self.assertEqual(list(empty.iterdir()), [])

    def test_non_runtime_resolver_keeps_original_empty_run_mask(self):
        resolver = mock.Mock()
        resolver.resolve.return_value = Path('/etc/resolv.conf')
        empty = agent.empty_mask()
        with mock.patch.object(agent, 'RESOLV_CONF', resolver):
            self.assertEqual(agent.runtime_mask(empty), empty)
        resolver.read_bytes.assert_not_called()
        self.assertFalse((agent.TMP / '.rkdev-run-mask').exists())

    def test_runtime_resolver_mask_rejects_symlink_and_non_home_temporary_path(self):
        resolver = mock.Mock()
        resolver.resolve.return_value = Path('/run/systemd/resolve/resolv.conf')
        resolver.is_file.return_value = True
        resolver.read_bytes.return_value = b'nameserver 192.0.2.1\n'
        empty = agent.empty_mask()
        with mock.patch.object(agent, 'RESOLV_CONF', resolver):
            with self.assertRaisesRegex(ValueError, 'outside'):
                agent.runtime_mask(empty, {'TMPDIR': '/tmp'})
            (agent.TMP / '.rkdev-run-mask').symlink_to(self.source, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, 'symlink'):
                agent.runtime_mask(empty)
        self.assertEqual(sorted(p.name for p in self.source.iterdir()), ['main.txt'])

    def test_reserved_temp_environment_rejected(self):
        bad = dict(self.config, env={'GOTMPDIR': '/tmp'})
        with self.assertRaises(ValueError):
            agent.config_for({'config': bad})
        config = dict(self.config, env={'GOPATH': '/tmp'})
        with self.assertRaises(ValueError):
            agent.config_for({'config': config})

    def test_doctor_wrong_home_disk_does_not_create_temporary_files(self):
        with mock.patch.object(agent, 'storage_is_separate', return_value=False), \
                mock.patch.object(agent, 'temporary') as temporary:
            result = agent.doctor({'config': self.config})
        self.assertFalse(result['ok'])
        temporary.assert_not_called()

    def test_project_name_cannot_change_remote_directory(self):
        with agent.lock_project(self.config):
            pass
        changed = dict(self.config, remote_dir=str(self.home / 'workspace/other'))
        with self.assertRaisesRegex(ValueError, '绑定'):
            with agent.lock_project(changed):
                self.fail('same project name reused for another remote_dir')

    def test_dead_or_reused_worker_pid_becomes_persistent_failure(self):
        config, run, fd = self.prepare_worker()
        os.close(fd)
        result = agent.read_json(run / 'result.json')
        identity = {'pid': 123, 'starttime': '100', 'boot_id': 'boot'}
        result.update(status='running', worker_identity=identity)
        agent.atomic_json(run / 'result.json', result)
        with mock.patch.object(agent, 'process_identity', return_value=dict(identity, starttime='200')):
            result = agent.status({'config': config, 'run_id': run.name})
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['reason'], 'interrupted')
        self.assertEqual(agent.read_json(run / 'result.json')['reason'], 'interrupted')

    def test_live_worker_identity_keeps_running(self):
        config, run, fd = self.prepare_worker()
        os.close(fd)
        result = agent.read_json(run / 'result.json')
        identity = {'pid': 123, 'starttime': '100', 'boot_id': 'boot'}
        result.update(status='running', worker_identity=identity)
        agent.atomic_json(run / 'result.json', result)
        with mock.patch.object(agent, 'process_identity', return_value=identity):
            result = agent.status({'config': config, 'run_id': run.name})
        self.assertEqual(result['status'], 'running')

    def test_worker_rejects_source_edited_after_start(self):
        config, run, fd = self.prepare_worker()
        (self.source / 'main.txt').write_text('edited after start')
        result = self.run_worker(config, run, fd)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('expected_digest', result['error'])
        self.assertEqual(result['stages'], [])

    def test_start_rejects_wrong_expected_version_before_spawn(self):
        with mock.patch.object(agent.shutil, 'which', return_value='/usr/bin/bwrap'), \
                mock.patch.object(agent.subprocess, 'Popen') as popen:
            with self.assertRaisesRegex(ValueError, 'expected_digest'):
                agent.start({'config': self.config, 'stages': ['build'], 'expected_digest': 'wrong'})
        popen.assert_not_called()

    def test_bwrap_loader_environment_does_not_receive_config_values(self):
        configured = {'LD_AUDIT': '/home/dev-lxh/audit.so', 'EXAMPLE': 'needed inside sandbox'}
        with mock.patch.object(agent.shutil, 'which', return_value='/usr/bin/bwrap'):
            arguments = agent.sandbox_command('true', self.source, self.home / 'tmp/empty', configured)
        self.assertIn('--clearenv', arguments)
        index = arguments.index('LD_AUDIT')
        self.assertEqual(arguments[index - 1:index + 2], ['--setenv', 'LD_AUDIT', configured['LD_AUDIT']])
        self.assertNotIn('LD_AUDIT', agent.launcher_environment())

    def test_failed_apply_restores_preexisting_source(self):
        files = {'main.txt': b'changed', 'z.txt': b'new file'}
        request = self.push_request(self.proposed(files))
        real_replace = agent.os.replace
        def replace(source, destination):
            if 'incoming' in str(source) and str(destination).endswith('/z.txt'):
                raise OSError('injected disk failure')
            return real_replace(source, destination)
        with mock.patch.object(agent.os, 'replace', side_effect=replace):
            with self.assertRaisesRegex(OSError, 'injected'):
                agent.push(request, self.archive(files))
        self.assertEqual((self.source / 'main.txt').read_text(), 'old source\n')
        self.assertFalse((self.source / 'z.txt').exists())

    def test_file_to_directory_install_failure_restores_original_file(self):
        (self.source / 'node').write_bytes(b'original node')
        before = agent.source_manifest(self.config)
        proposed = dict(before)
        proposed.pop('node')
        proposed.update(self.proposed({'node/child': b'child'}))
        request = self.push_request(proposed, ['node'])
        real_replace = agent.os.replace
        def replace(source, destination):
            if 'incoming' in str(source):
                raise OSError('injected install failure')
            return real_replace(source, destination)
        with mock.patch.object(agent.os, 'replace', side_effect=replace):
            with self.assertRaisesRegex(OSError, 'install failure'):
                agent.push(request, self.archive({'node/child': b'child'}))
        self.assertEqual((self.source / 'node').read_bytes(), b'original node')
        self.assertEqual(agent.source_manifest(self.config), before)

    def test_file_to_directory_success(self):
        (self.source / 'node').write_bytes(b'original node')
        proposed = agent.source_manifest(self.config)
        proposed.pop('node')
        proposed.update(self.proposed({'node/child': b'child'}))
        result = agent.push(self.push_request(proposed, ['node']),
                            self.archive({'node/child': b'child'}))
        self.assertEqual(result['manifest'], proposed)
        self.assertEqual((self.source / 'node/child').read_bytes(), b'child')

    def test_rollback_failure_retains_recovery_backup(self):
        (self.source / 'node').write_bytes(b'original node')
        proposed = agent.source_manifest(self.config)
        proposed.pop('node')
        proposed.update(self.proposed({'node/child': b'child'}))
        request = self.push_request(proposed, ['node'])
        real_replace = agent.os.replace
        def replace(source, destination):
            if 'incoming' in str(source) or 'rollback' in str(source):
                raise OSError('injected persistent storage failure')
            return real_replace(source, destination)
        with mock.patch.object(agent.os, 'replace', side_effect=replace):
            with self.assertRaisesRegex(ValueError, '备份保留'):
                agent.push(request, self.archive({'node/child': b'child'}))
        recovery = list((self.home / 'tmp').glob('rkdev-push-*/rollback/node'))
        self.assertEqual(len(recovery), 1)
        self.assertEqual(recovery[0].read_bytes(), b'original node')

    def test_directory_to_file_is_refused_before_source_changes(self):
        (self.source / 'node').mkdir()
        (self.source / 'node/child').write_bytes(b'original child')
        before = agent.source_manifest(self.config)
        proposed = dict(before)
        proposed.pop('node/child')
        proposed.update(self.proposed({'node': b'new file'}))
        with self.assertRaisesRegex(ValueError, '目录转换为文件'):
            agent.push(self.push_request(proposed, ['node/child']), self.archive({'node': b'new file'}))
        self.assertEqual(agent.source_manifest(self.config), before)

    def test_different_names_cannot_lock_the_same_remote_directory(self):
        alias = dict(self.config, name='alias')
        with agent.lock_project(self.config):
            with self.assertRaisesRegex(ValueError, '重叠'):
                with agent.lock_project(alias):
                    self.fail('alias bypassed source lock')

    def test_parent_child_source_roots_cannot_be_registered(self):
        child = dict(self.config, name='child', remote_dir=str(self.source / 'child'))
        with agent.lock_project(self.config):
            with self.assertRaisesRegex(ValueError, '重叠'):
                with agent.lock_project(child):
                    self.fail('nested source root bypassed source lock')

    def test_unrelated_projects_may_run_concurrently(self):
        unrelated = dict(self.config, name='other', remote_dir=str(self.home / 'workspace/other'))
        with agent.lock_project(self.config):
            with agent.lock_project(unrelated):
                pass

    def test_native_worker_receives_managed_environment_and_records_policy(self):
        config, run, fd = self.prepare_worker(
            {'build': ['printf "%s" "$RKDEV_VALUE" > native-env; '
                       'test "$TMPDIR" = "$GOTMPDIR"; '
                       'case "$TMPDIR" in "$HOME"/tmp/*) ;; *) exit 8 ;; esac'],
             'test': ['test -f native-env'], 'run': []},
            artifacts=['native-env'], sandbox='off', env={'RKDEV_VALUE': 'native value'})
        with mock.patch.object(agent, 'sandbox_command') as sandbox_command, \
                mock.patch.object(agent, 'empty_mask') as empty_mask, \
                mock.patch.object(agent, 'inspect_environment', return_value={'sandbox': 'none'}):
            agent.worker(run, fd)
        result = agent.read_json(run / 'result.json')
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(result['execution_policy'], common.execution_policy(config))
        self.assertFalse(result['execution_policy']['enabled'])
        self.assertEqual((run / 'work/native-env').read_text(), 'native value')
        self.assertIn('sandbox=none', (run / 'task.log').read_text())
        sandbox_command.assert_not_called()
        empty_mask.assert_not_called()

    def test_native_version_probe_uses_task_environment(self):
        config = dict(self.config, sandbox='off', env={'RKDEV_VALUE': 'probe value'})
        task_tmp = agent.mkdir(self.home / 'tmp/version-probe')
        completed = subprocess.CompletedProcess([], 0, stdout=b'tool version\n')
        with mock.patch.object(agent.subprocess, 'run', return_value=completed) as run, \
                mock.patch.object(agent, 'sandbox_command') as sandbox_command:
            info = agent.inspect_environment(config, self.source, task_tmp, None,
                                             self.home / 'unused-run', time.monotonic() + 5)
        self.assertEqual(info['sandbox'], 'none')
        self.assertEqual(run.call_args.kwargs['env']['RKDEV_VALUE'], 'probe value')
        self.assertEqual(run.call_args.kwargs['env']['TMPDIR'], str(task_tmp))
        self.assertEqual(run.call_args.args[0][:2], ['/bin/sh', '-c'])
        sandbox_command.assert_not_called()

    def test_native_start_saves_policy_without_checking_bwrap(self):
        config = dict(self.config, sandbox='off')
        with mock.patch.object(agent.shutil, 'which') as which, \
                mock.patch.object(agent.subprocess, 'Popen', return_value=mock.Mock(pid=123)), \
                mock.patch.object(agent, 'process_identity', return_value=None):
            response = agent.start({'config': config, 'stages': ['build']})
        which.assert_not_called()
        run = agent.run_path(config, response['run_id'])
        policy = common.execution_policy(config)
        self.assertEqual(response['execution_policy'], policy)
        self.assertEqual(agent.read_json(run / 'request.json')['execution_policy'], policy)
        self.assertEqual(agent.read_json(run / 'result.json')['execution_policy'], policy)

    def test_native_doctor_does_not_require_or_run_bwrap(self):
        config = dict(self.config, sandbox='off')
        with mock.patch.object(agent, 'storage_is_separate', return_value=True), \
                mock.patch.object(agent.shutil, 'which') as which, \
                mock.patch.object(agent, 'empty_mask') as empty_mask, \
                mock.patch.object(agent.subprocess, 'run') as run:
            result = agent.doctor({'config': config})
        self.assertTrue(result['ok'])
        self.assertTrue(result['temporary_directory'])
        self.assertFalse(result['execution_policy']['enabled'])
        which.assert_not_called()
        empty_mask.assert_not_called()
        run.assert_not_called()

    def test_explicit_sandbox_on_does_not_fall_back_when_bwrap_missing(self):
        config = dict(self.config, sandbox='on', intent='benchmark')
        with mock.patch.object(agent.shutil, 'which', return_value=None), \
                mock.patch.object(agent.subprocess, 'Popen') as popen:
            with self.assertRaisesRegex(ValueError, '缺少 bwrap'):
                agent.start({'config': config, 'stages': ['build']})
        popen.assert_not_called()


if __name__ == '__main__':
    unittest.main()
