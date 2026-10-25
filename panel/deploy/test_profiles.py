"""No-device tests: private store transactions and real selector graph semantics."""
import copy
import json
from pathlib import Path
import tempfile
import time
import unittest
import urllib.parse
from unittest.mock import patch

import profiles


class Legacy:
    def __init__(self, root):
        self.ROOT = root
        root.mkdir()
        self.state = dict(mode='rule', lan=False, tun=False, system_proxy=True,
                          secret='never-return-controller-secret', selections={},
                          subscription={'url': 'https://secret.vendor.example/sub?token=NEVER_RETURN'})
        self.validations = []
        self.saved = []
        self.fail_group = None
        self.proxies = {
            'GLOBAL': dict(type='Selector', all=['节点选择', 'DIRECT'], now='节点选择'),
            '节点选择': dict(type='Selector', all=['自动选择', '东京', 'DIRECT'], now='自动选择'),
            '自动选择': dict(type='URLTest', all=['香港', '东京', 'cycle'], now='香港', fixed=''),
            'cycle': dict(type='Selector', all=['自动选择'], now='自动选择'),
            '香港': dict(type='Shadowsocks', alive=True, history=[{'delay': 35}]),
            '东京': dict(type='Trojan', alive=True, history=[]),
            'DIRECT': dict(type='Direct'),
        }

    def source_config(self, source):
        data = json.loads(source)
        if not data.get('proxies') and not data.get('proxy-providers'):
            raise ValueError('missing proxies')
        return data

    def render(self, source, state):
        return source

    def validate(self, source):
        self.validations.append(source)
        if 'INVALID' in source:
            raise RuntimeError('may contain password=NEVER_RETURN')

    def load_state(self):
        return copy.deepcopy(self.state)

    def save_state(self, state):
        self.saved.append(copy.deepcopy(state))
        self.state = copy.deepcopy(state)

    def active(self):
        return True

    def api(self, state, endpoint, method='GET', data=None, timeout=12):
        if endpoint == '/proxies':
            return {'proxies': copy.deepcopy(self.proxies)}
        name = urllib.parse.unquote(endpoint.split('/')[2])
        if '/delay?' in endpoint:
            return {'delay': 29}
        if name == self.fail_group:
            raise RuntimeError('test failure')
        if method == 'PUT':
            if data['name'] not in self.proxies[name]['all']:
                raise ValueError('not member')
            self.proxies[name]['now'] = data['name']
            if self.proxies[name]['type'] != 'Selector':
                self.proxies[name]['fixed'] = data['name']
        elif method == 'DELETE':
            self.proxies[name]['fixed'] = ''
        return {}


def source(label='节点'):
    return json.dumps({'proxies': [{'name': label, 'type': 'ss', 'password': 'NEVER_RETURN'}]})


class Fixture:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.legacy = Legacy(self.root / 'legacy')
        (self.legacy.ROOT / 'source.yaml').write_text(source('当前节点'))
        self.calls, self.fail_apply = [], False
        self.manager = profiles.Manager(self.clash, self.root / 'profiles', self.legacy,
                                        lambda url: (source('新节点'), {'download': 8, 'total': 100}))

    def tearDown(self):
        self.temp.cleanup()

    def clash(self, req):
        self.calls.append(req)
        if self.fail_apply:
            raise ValueError('Mihomo 配置校验失败')
        self.legacy.state['subscription'] = req.get('subscription')
        (self.legacy.ROOT / 'source.yaml').write_text(req['source'])
        return {}

    def run_action(self, action, **kw):
        return self.manager.profiles(dict(action=action, **kw))


class ProfileTests(Fixture, unittest.TestCase):
    def test_migration_private_and_bounded(self):
        view = self.run_action('profile-list')
        self.assertEqual(view['items'][0]['name'], '当前配置')
        self.assertEqual(view['items'][0]['kind'], 'url')
        text = json.dumps(view)
        for secret in ('NEVER_RETURN', 'token=', 'never-return-controller-secret', 'https://'):
            self.assertNotIn(secret, text)
        for path in (self.manager.root / 'index.json', self.manager.source_path(view['activeId'])):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.manager.root.stat().st_mode & 0o777, 0o700)

    def test_import_does_not_activate_and_switch_preserves_flags(self):
        before = self.run_action('profile-list')
        after = self.run_action('profile-import', name='厂商 B', url='clash://install-config?url=https%3A%2F%2Fb.example%2Fsub%3Ftoken%3DNEVER_RETURN')
        self.assertEqual(after['activeId'], before['activeId'])
        self.assertEqual(len(self.calls), 0)
        identity = after['items'][-1]['id']
        switched = self.run_action('profile-activate', id=identity)
        self.assertEqual(switched['activeId'], identity)
        self.assertEqual(self.calls[-1]['subscription']['url'], 'https://b.example/sub?token=NEVER_RETURN')
        self.assertEqual((self.legacy.state['mode'], self.legacy.state['lan'], self.legacy.state['tun'], self.legacy.state['system_proxy']), ('rule', False, False, True))

    def test_failed_activation_restores_index_and_source(self):
        view = self.run_action('profile-import', name='B', source=source('新节点'))
        identity = view['items'][-1]['id']
        previous = (self.manager.root / 'index.json').read_bytes()
        self.fail_apply = True
        with self.assertRaises(ValueError):
            self.run_action('profile-activate', id=identity)
        self.assertEqual((self.manager.root / 'index.json').read_bytes(), previous)
        self.assertEqual(self.run_action('profile-list')['activeId'], view['activeId'])

    def test_active_update_failure_keeps_private_original(self):
        before = self.run_action('profile-list')
        identity = before['activeId']
        old_source = self.manager.source_path(identity).read_bytes()
        self.fail_apply = True
        with self.assertRaises(ValueError):
            self.run_action('profile-update', id=identity)
        self.assertEqual(self.run_action('profile-list'), before)
        self.assertEqual(self.manager.source_path(identity).read_bytes(), old_source)

    def test_pending_tun_and_active_delete_are_blocked(self):
        view = self.run_action('profile-list')
        (self.legacy.ROOT / 'pending.json').write_text('{}')
        with self.assertRaises(ValueError):
            self.run_action('profile-activate', id=view['activeId'])
        with self.assertRaises(ValueError):
            self.run_action('profile-remove', id=view['activeId'])
        self.assertEqual(len(self.calls), 0)

    def test_update_inactive_rename_delete(self):
        view = self.run_action('profile-import', name='B', url='https://b.example/sub')
        identity = view['items'][-1]['id']
        self.run_action('profile-update', id=identity)
        self.assertEqual(len(self.calls), 0)
        renamed = self.run_action('profile-rename', id=identity, name=' 新名称 ')
        self.assertEqual(renamed['items'][-1]['name'], '新名称')
        self.run_action('profile-remove', id=identity)
        self.assertFalse(self.manager.source_path(identity).exists())

    def test_file_update_and_invalid_sources_sanitized(self):
        view = self.run_action('profile-import', name='文件', source=source())
        with self.assertRaises(ValueError):
            self.run_action('profile-update', id=view['items'][-1]['id'])
        with self.assertRaises(ValueError) as exc:
            self.run_action('profile-import', name='错误', source=source('INVALID'))
        self.assertNotIn('NEVER_RETURN', str(exc.exception))
        with self.assertRaises(ValueError):
            self.manager.source_path('../escape')

    def test_profile_count_and_bytes_budget(self):
        for i in range(19):
            self.run_action('profile-import', name=str(i), source=source())
        with self.assertRaises(ValueError):
            self.run_action('profile-import', name='over', source=source())
        data = self.manager.index()
        data['items'] = data['items'][:1]
        data['items'][0]['size'] = profiles.MAX_BYTES
        profiles.atomic(self.manager.root / 'index.json', data)
        with self.assertRaises(ValueError):
            self.run_action('profile-import', name='overbytes', source=source())

    def test_aliases_allowed_cycles_rejected(self):
        shared = {'password': 's'}
        self.legacy.source_config = lambda _: {'proxies': [dict(name='a', opts=shared), dict(name='b', opts=shared)]}
        self.assertEqual(self.manager.check_source(source(), False), 2)
        cycle = []
        cycle.append(cycle)
        self.legacy.source_config = lambda _: {'proxies': cycle}
        with self.assertRaises(ValueError):
            self.manager.check_source(source(), False)


class NodeTests(Fixture, unittest.TestCase):
    def test_flat_list_and_selected_leaf(self):
        view = self.manager.nodes()
        self.assertEqual(view['selectionGroup'], '节点选择')
        self.assertEqual(view['selected'], '香港')
        self.assertEqual({i['name'] for i in view['items']}, {'香港', '东京'})
        self.assertTrue(all(i['selectable'] for i in view['items']))
        self.assertNotIn('NEVER_RETURN', json.dumps(view))

    def test_direct_and_nested_manual_selection(self):
        result = self.manager.select('东京')
        self.assertEqual(result['selected'], '东京')
        result = self.manager.select('香港')
        self.assertEqual(result['selected'], '香港')
        self.assertEqual(self.legacy.proxies['自动选择']['fixed'], '香港')
        self.assertEqual(self.legacy.state['selections']['节点选择'], '自动选择')

    def test_global_controls_global_chain(self):
        self.legacy.state['mode'] = 'global'
        result = self.manager.select('东京')
        self.assertEqual(result['selectionGroup'], 'GLOBAL')
        self.assertEqual(result['selected'], '东京')
        self.assertEqual(self.legacy.state['mode'], 'global')

    def test_failed_parent_selection_rolls_back_child(self):
        self.legacy.proxies['节点选择']['all'] = ['自动选择']
        self.legacy.fail_group = '节点选择'
        with self.assertRaises(ValueError):
            self.manager.select('东京')
        self.assertEqual(self.legacy.proxies['自动选择']['fixed'], '')
        self.assertEqual(len(self.legacy.saved), 0)

    def test_delay_only_leaf(self):
        self.assertEqual(self.manager.delay('东京'), {'node': '东京', 'delay': 29})
        with self.assertRaises(ValueError):
            self.manager.delay('节点选择')

    def test_large_topology_traverses_once_per_group(self):
        leaves = {f'node-{i:04d}': dict(type='Trojan', history=[]) for i in range(2048)}
        names = list(leaves)
        groups = {f'group-{i:03d}': dict(type='Selector', all=names[i * 100:(i + 1) * 100], now=names[min(i * 100, 2047)]) for i in range(21)}
        groups.update({f'chain-{i:03d}': dict(type='Selector', all=['group-000'], now='group-000') for i in range(106)})
        groups['节点选择'] = dict(type='Selector', all=list(groups), now='group-000')
        self.assertEqual(len(groups), 128)
        self.legacy.proxies = dict(leaves, **groups)
        calls = []
        paths = self.manager.paths
        def counted(proxy_map, root):
            calls.append(root)
            return paths(proxy_map, root)
        self.manager.paths = counted
        start = time.monotonic()
        view = self.manager.nodes()
        elapsed = time.monotonic() - start
        self.assertEqual(view['selectionGroup'], '节点选择')
        self.assertEqual(len(view['items']), 2048)
        self.assertTrue(all(item['selectable'] for item in view['items']))
        self.assertLessEqual(len(calls), 129)  # 128 roots + one final shared path map.
        self.assertLess(elapsed, 3.0)  # A deliberately loose portable upper bound.

    def test_rule_mode_does_not_claim_global_selector_changes_rules(self):
        self.legacy.proxies = {'GLOBAL': dict(type='Selector', all=['东京'], now='东京'), '东京': dict(type='Trojan')}
        view = self.manager.nodes()
        self.assertFalse(view['manualAvailable'])
        self.assertFalse(view['items'][0]['selectable'])


class URLTests(unittest.TestCase):
    def test_import_url_and_header(self):
        uri = 'clash://install-config?url=https%3A%2F%2Fprovider.example%2Fsub%3Ftoken%3Dsecret&name=Vendor'
        self.assertEqual(profiles.subscription_url(uri), 'https://provider.example/sub?token=secret')
        for uri in ('file:///etc/shadow', 'https://x:invalid/sub', 'clash://bad?url=https://x', 'https://x/sub\nInjected:bad'):
            with self.assertRaises(ValueError) as exc:
                profiles.subscription_url(uri)
            self.assertNotIn(uri, str(exc.exception))
        self.assertEqual(profiles.usage_header('upload=1; download=2; total=3; expire=4; url=secret'), {'upload': 1, 'download': 2, 'total': 3, 'expire': 4})

    def test_fetch_error_never_returns_url_or_remote_exception(self):
        with patch('profiles.urllib.request.build_opener', side_effect=ValueError('https://secret.example/sub?token=NEVER_RETURN')):
            with self.assertRaises(ValueError) as exc:
                profiles.fetch('https://secret.example/sub?token=NEVER_RETURN')
        self.assertNotIn('NEVER_RETURN', str(exc.exception))
        self.assertNotIn('secret.example', str(exc.exception))
        self.assertEqual(profiles.signal.getitimer(profiles.signal.ITIMER_REAL), (0.0, 0.0))


if __name__ == '__main__':
    unittest.main()
