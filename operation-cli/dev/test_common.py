import os
from pathlib import Path
import tempfile
import unittest

from rkdev_common import checked_path, digest, ensure_home, execution_policy, manifest, safe_relpath, validate_config


class CommonTests(unittest.TestCase):
    def setUp(self):
        parent = Path(__file__).resolve().parents[2] / '.rkdev/tmp'
        parent.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=parent)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def config(self, **updates):
        value = {'name': 'demo', 'commands': {'build': ['cmake --build build'], 'test': ['ctest --test-dir build']}}
        value.update(updates)
        return value

    def test_no_system_disk_or_workspace_parent_targets(self):
        for target in ('/tmp/demo', '/data/demo', '/home/dev-lxh', '/home/dev-lxh/tmp', '/home/dev-lxh/workspace', '/home/dev-lxh/workspace/../other'):
            with self.subTest(target=target), self.assertRaises(ValueError):
                validate_config(self.config(remote_dir=target))
        self.assertEqual(validate_config(self.config())['remote_dir'], '/home/dev-lxh/workspace/demo')
        with self.assertRaises(ValueError):
            ensure_home('/data/output')

    def test_no_parent_or_symlink_escape(self):
        for value in ('../escape', '/escape', 'a/../escape', 'a//b', 'a\\b', './x', 'a\nb'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                safe_relpath(value)
        (self.root / 'link').symlink_to(self.root.parent, target_is_directory=True)
        with self.assertRaises(ValueError):
            checked_path(self.root, 'link/escape')

    def test_fingerprint_changes_with_contents_and_executable_bit(self):
        p = self.root / 'hello.cpp'
        p.write_text('int main() { return 0; }\n')
        first = manifest(self.root)
        p.write_text('int main() { return 1; }\n')
        second = manifest(self.root)
        self.assertNotEqual(digest(first), digest(second))
        p.chmod(0o755)
        self.assertNotEqual(digest(second), digest(manifest(self.root)))

    def test_build_and_secret_directories_do_not_enter_source(self):
        config = validate_config(self.config())
        for directory in ('.git', '.rkdev', 'build', '.secrets'):
            p = self.root / directory
            p.mkdir()
            (p / 'payload').write_text('excluded')
        (self.root / 'src').mkdir()
        (self.root / 'src' / 'hello.cpp').write_text('hello')
        self.assertEqual(list(manifest(self.root, config['exclude'])), ['src/hello.cpp'])

    def test_symlink_sources_fail_before_transfer(self):
        (self.root / 'link').symlink_to('/etc/passwd')
        with self.assertRaises(ValueError):
            manifest(self.root)

    def test_temp_and_preload_overrides_are_rejected(self):
        for key in ('HOME', 'TMPDIR', 'GOTMPDIR', 'XDG_CACHE_HOME', 'LD_PRELOAD'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_config(self.config(env={key: '/tmp'}))

    def test_regular_development_defaults_to_sandbox(self):
        policy = execution_policy(validate_config(self.config()))
        self.assertTrue(policy['enabled'])
        self.assertEqual(policy['reason'], 'default_sandbox')

    def test_performance_intent_keywords_default_to_native(self):
        for intent in ('性能分析', '运行 Benchmark', '对比两个实现', 'performance profiling'):
            with self.subTest(intent=intent):
                policy = execution_policy(validate_config(self.config(intent=intent)))
                self.assertFalse(policy['enabled'])
                self.assertTrue(policy['matched_keywords'])

    def test_benchmark_command_is_detected_without_chat_intent(self):
        config = validate_config(self.config())
        config['commands']['run'] = ['./build/benchmark --repetitions 3']
        self.assertFalse(execution_policy(config)['enabled'])

    def test_explicit_selection_overrides_automatic_keywords(self):
        self.assertTrue(execution_policy(validate_config(self.config(sandbox='on', intent='benchmark')))['enabled'])
        self.assertFalse(execution_policy(validate_config(self.config(sandbox='off')))['enabled'])

    def test_invalid_policy_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_config(self.config(sandbox='sometimes'))


if __name__ == '__main__':
    unittest.main()
