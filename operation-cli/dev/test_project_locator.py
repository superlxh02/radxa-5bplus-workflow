"""Project discovery policy tests; all fixtures stay under project .rkdev/tmp."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


REPOSITORY = Path(__file__).resolve().parents[2]
SCRIPT = REPOSITORY / 'skills/gpt/rock5bplus/scripts/locate-project.py'
LOCATOR = {'__file__': str(SCRIPT), '__name__': 'locator_test'}
exec(compile(SCRIPT.read_text(), str(SCRIPT), 'exec'), LOCATOR)


class ProjectLocatorTests(unittest.TestCase):
    def setUp(self):
        parent = REPOSITORY / '.rkdev/tmp'
        parent.mkdir(parents=True, exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(prefix='project-locator-', dir=parent)
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)

    def project(self, name):
        root = self.base / name
        for relative in LOCATOR['REQUIRED_FILES']:
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('module radxa-tools\n' if relative.endswith('go.mod') else 'fixture\n')
        (root / 'operation-cli/internal/remote').mkdir(parents=True)
        return root

    def locate(self, *options, cwd=None, search_home=None):
        args = LOCATOR['parser']().parse_args(['--hint-file', str(self.base / 'hint.json'), *options])
        return LOCATOR['locate'](args, current_dir=cwd or Path('/'),
                                 user_home=search_home or self.base)

    def test_defaults_search_home_at_depth_ten(self):
        args = LOCATOR['parser']().parse_args([])
        self.assertEqual(args.max_depth, 10)
        self.assertEqual(args.max_dirs, 20000)

    def test_renamed_and_moved_checkout_is_found_by_structure(self):
        previous = self.project('old-name')
        (self.base / 'hint.json').write_text(json.dumps({'root': str(previous)}))
        destination = self.base / 'new parent' / '开发板 已搬家'
        destination.parent.mkdir()
        previous.rename(destination)
        result = self.locate()
        self.assertEqual(result['root'], str(destination))
        self.assertEqual(result['backup_dir'], str(destination / 'backup/data'))
        self.assertEqual(result['source'], 'search')
        self.assertFalse((destination / 'backup').exists())

    def test_current_subdirectory_takes_nearest_project_ancestor(self):
        root = self.project('checkout')
        self.assertEqual(self.locate(cwd=root / 'operation-cli/internal')['root'], str(root))

    def test_cwd_wins_over_valid_hint_and_stale_environment(self):
        root, other = self.project('current'), self.project('old-copy')
        (self.base / 'hint.json').write_text(json.dumps({'root': str(other)}))
        with mock.patch.dict(os.environ, {'ROCK5BPLUS_PROJECT': str(other)}):
            result = self.locate(cwd=root / 'operation-cli')
        self.assertEqual(result['root'], str(root))
        self.assertEqual(result['source'], 'cwd')

    def test_environment_is_not_an_automatic_override(self):
        root = self.project('valid')
        with mock.patch.dict(os.environ, {'ROCK5BPLUS_PROJECT': '/missing/project'}):
            self.assertEqual(self.locate()['root'], str(root))

    def test_hint_outside_home_does_not_insert_a_candidate_or_search_scope(self):
        other = self.project('elsewhere')
        search_home = self.base / 'isolated-home'
        search_home.mkdir()
        (self.base / 'hint.json').write_text(json.dumps({'root': str(other)}))
        with self.assertRaises(LOCATOR['LocationError']) as error:
            self.locate(search_home=search_home)
        self.assertEqual(error.exception.reason, 'not_found')

    def test_root_at_depth_ten_is_found_despite_deeper_directories(self):
        path = '/'.join('level%d' % index for index in range(1, 11))
        root = self.project(path)
        (root / 'more/deeper/still-deeper').mkdir(parents=True)
        self.assertEqual(self.locate()['root'], str(root))

    def test_depth_eleven_is_not_visited_or_found(self):
        path = '/'.join('level%d' % index for index in range(1, 12))
        root = self.project(path)
        checked = []
        original = LOCATOR['is_project']
        def record(candidate):
            checked.append(Path(candidate))
            return original(candidate)
        with mock.patch.dict(LOCATOR, {'is_project': record}):
            with self.assertRaises(LOCATOR['LocationError']) as error:
                self.locate()
        self.assertEqual(error.exception.reason, 'not_found')
        self.assertNotIn(root, checked)
        for candidate in checked:
            if self.base in candidate.parents or candidate == self.base:
                self.assertLessEqual(len(candidate.relative_to(self.base).parts), 10)

    def test_user_can_explicitly_choose_a_project_beyond_default_depth(self):
        root = self.project('/'.join('level%d' % index for index in range(1, 12)))
        result = self.locate('--root', str(root))
        self.assertEqual((result['root'], result['source']), (str(root), 'explicit'))

    def test_depth_cannot_be_raised_beyond_policy(self):
        with self.assertRaises(LOCATOR['LocationError']) as error:
            self.locate('--max-depth', '11')
        self.assertEqual(error.exception.reason, 'invalid_depth')
        self.assertEqual(error.exception.payload(self.base)['action'], 'ask_path')

    def test_default_clone_under_hidden_local_is_searchable(self):
        root = self.project('.local/radxa-5bplus-workflow')
        self.assertEqual(self.locate()['root'], str(root))

    def test_invalid_explicit_path_requests_another_path_without_fallback(self):
        self.project('valid')
        with self.assertRaises(LOCATOR['LocationError']) as error:
            self.locate('--root', str(self.base / 'missing'))
        self.assertEqual(error.exception.reason, 'invalid_root')

    def test_multiple_candidates_request_user_choice(self):
        one, two = self.project('one'), self.project('two')
        with self.assertRaises(LOCATOR['LocationError']) as error:
            self.locate()
        payload = error.exception.payload(self.base)
        self.assertEqual(payload['action'], 'ask_path')
        self.assertEqual(payload['reason'], 'multiple_candidates')
        self.assertEqual(payload['candidates'], [str(one), str(two)])

    def test_not_found_requests_path_then_separate_clone_approval_without_writes(self):
        before = sorted(str(path) for path in self.base.rglob('*'))
        with self.assertRaises(LOCATOR['LocationError']) as error:
            self.locate()
        payload = error.exception.payload(self.base)
        self.assertEqual(payload['action'], 'ask_path')
        self.assertEqual(payload['repository_url'], 'https://github.com/superlxh02/radxa-5bplus-workflow')
        self.assertEqual(payload['default_clone_dir'], str(self.base / '.local/radxa-5bplus-workflow'))
        self.assertIn('AI 弹窗询问项目路径', payload['message'])
        self.assertIn('另问是否同意', payload['message'])
        self.assertIn('未明确同意不得克隆', payload['message'])
        self.assertEqual(before, sorted(str(path) for path in self.base.rglob('*')))

    def test_directory_budget_never_selects_a_partial_candidate(self):
        self.project('one')
        self.project('two')
        with self.assertRaises(LOCATOR['LocationError']) as error:
            self.locate('--max-dirs', '2')
        self.assertEqual(error.exception.reason, 'incomplete_search')
        self.assertEqual(error.exception.payload(self.base)['action'], 'ask_path')

    def test_permission_failure_requests_path_even_with_a_candidate(self):
        self.project('one')
        blocked = self.base / 'blocked'
        blocked.mkdir()
        original = LOCATOR['os'].scandir
        def restricted(path):
            if Path(path) == blocked:
                raise PermissionError('fixture permission failure')
            return original(path)
        with mock.patch.object(LOCATOR['os'], 'scandir', side_effect=restricted):
            with self.assertRaises(LOCATOR['LocationError']) as error:
                self.locate()
        self.assertEqual(error.exception.reason, 'incomplete_search')
        self.assertEqual(error.exception.payload(self.base)['action'], 'ask_path')

    def test_false_directory_with_repository_name_is_not_a_project(self):
        false_root = self.base / 'radxa-5bplus-workflow'
        false_root.mkdir()
        (false_root / 'readme.md').write_text('not a checkout')
        with self.assertRaises(LOCATOR['LocationError']):
            self.locate()

    def test_invalid_module_name_is_not_a_checkout(self):
        root = self.project('looks-real')
        (root / 'operation-cli/go.mod').write_text('module another-project\n')
        with self.assertRaises(LOCATOR['LocationError']):
            self.locate('--root', str(root))

    def test_cli_error_is_machine_readable_and_does_not_clone(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), '--root', str(self.base / 'missing'), '--json'],
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        payload = json.loads(result.stdout)
        self.assertEqual(payload, json.loads(result.stderr))
        self.assertEqual(payload['action'], 'ask_path')
        self.assertEqual(payload['default_clone_dir'], str(Path.home() / '.local/radxa-5bplus-workflow'))
        self.assertFalse((self.base / 'missing').exists())

    def test_platform_scripts_are_distinct_files_with_common_behavior(self):
        peer = REPOSITORY / 'skills/claude/rock5bplus/scripts/locate-project.py'
        self.assertEqual(SCRIPT.read_bytes(), peer.read_bytes())
        self.assertNotEqual(SCRIPT.stat().st_ino, peer.stat().st_ino)


if __name__ == '__main__':
    unittest.main()
