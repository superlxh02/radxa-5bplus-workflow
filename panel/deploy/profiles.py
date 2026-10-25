"""Bounded, private Mihomo profiles and a flat manual-node adapter.

Only sanitized metadata leaves this module. The existing root-owned Clash
manager remains responsible for rendering, validation and rollback on activation.
"""
from contextlib import contextmanager
from collections import deque
import copy
import fcntl
import hashlib
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import signal
import tempfile
import time
import urllib.parse
import urllib.request

LIMIT = 8 * 1024 * 1024
MAX_BYTES = 32 * 1024 * 1024
MAX_PROFILES = 20
MAX_NODES = 2048
PROFILE_ROOT = Path('/data/rock-panel/profiles')
LEGACY_PATH = '/usr/local/libexec/rk5b-clash-agent.py'
ID = re.compile(r'^[a-f0-9]{24}$')
BUILTINS = {'DIRECT', 'REJECT', 'REJECT-DROP', 'PASS', 'COMPATIBLE', 'DNS'}
SELECTABLE = {'Selector', 'URLTest', 'Fallback'}


def atomic(path, value):
    raw = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
    fd, tmp = tempfile.mkstemp(prefix='.write-', dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as out:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def profile_name(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 80 or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError('档案名称须为 1–80 个字符，且不能含控制字符')
    return value.strip()


def subscription_url(value):
    if not isinstance(value, str) or not 0 < len(value) <= 16384:
        raise ValueError('订阅地址无效')
    value = value.strip()
    try:
        parsed = urllib.parse.urlsplit(value)
        if parsed.scheme.lower() in ('clash', 'clash-meta', 'clash-verge', 'clash-verge-rev'):
            if (parsed.netloc + parsed.path).strip('/') != 'install-config':
                raise ValueError()
            urls = urllib.parse.parse_qs(parsed.query).get('url', [])
            if len(urls) != 1:
                raise ValueError()
            value = urls[0].strip()
            parsed = urllib.parse.urlsplit(value)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.fragment or any(ord(c) < 33 for c in value):
            raise ValueError()
        parsed.port  # Validate malformed ports without ever returning the URL.
    except Exception:
        raise ValueError('仅支持 HTTP(S) 订阅地址或 Clash install-config 导入链接') from None
    return value


def source_host(url):
    # Host only; never expose path/query/userinfo (common subscription tokens).
    host = urllib.parse.urlsplit(url).hostname or ''
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    parts = host.split('.')
    return '*.' + '.'.join(parts[-2:]) if len(parts) > 2 else host


def usage_header(header):
    result = {}
    for part in (header or '').split(';'):
        pair = part.strip().split('=', 1)
        if len(pair) == 2 and pair[0] in ('upload', 'download', 'total', 'expire') and pair[1].isdigit():
            n = int(pair[1])
            if n <= (1 << 63) - 1:
                result[pair[0]] = n
    return result or None


class Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Restrict redirects too, including credentials supplied by a remote site.
        subscription_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url):
    # Socket timeouts alone do not bound a peer that drips headers/body forever.
    # The helper is a one-shot main-thread process on Linux; a real-time alarm
    # bounds the entire proxy + direct attempt, including header parsing.
    previous = signal.getsignal(signal.SIGALRM)
    deadline = time.monotonic() + 30
    def timed_out(*_):
        raise TimeoutError()
    signal.signal(signal.SIGALRM, timed_out)
    signal.setitimer(signal.ITIMER_REAL, 30)
    try:
        request = urllib.request.Request(url, headers={'User-Agent': 'clash-verge/v2.4.2', 'Accept': 'application/yaml,text/yaml,*/*'})
        for proxy in ({'http': 'http://127.0.0.1:7890', 'https': 'http://127.0.0.1:7890'}, {}):
            try:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxy), Redirects())
                with opener.open(request, timeout=8) as response:
                    raw = bytearray()
                    while True:
                        if time.monotonic() >= deadline:
                            raise ValueError()
                        chunk = response.read1(min(65536, LIMIT + 1 - len(raw)))
                        if not chunk:
                            break
                        raw.extend(chunk)
                        if len(raw) > LIMIT:
                            raise ValueError()
                    usage = usage_header(response.headers.get('subscription-userinfo'))
                if not 0 < len(raw) <= LIMIT:
                    raise ValueError()
                return raw.decode('utf-8-sig'), usage
            except Exception:
                if time.monotonic() >= deadline:
                    break
    except Exception:
        pass
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    raise ValueError('订阅下载失败或内容超过 8 MiB；原档案保留，地址未输出')


def load_legacy():
    spec = importlib.util.spec_from_file_location('rock_panel_legacy_clash', LEGACY_PATH)
    if spec is None or spec.loader is None:
        raise ValueError('Mihomo 管理模块尚未安装')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Manager:
    def __init__(self, clash, root=PROFILE_ROOT, legacy=None, downloader=fetch):
        self.clash, self.root = clash, Path(root)
        self.legacy, self.downloader = legacy or load_legacy(), downloader
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.root, 0o700)

    @contextmanager
    def legacy_lock(self):
        with (self.legacy.ROOT / '.manager.lock').open('a') as lock:
            deadline = time.monotonic() + 15
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise ValueError('Mihomo 正在执行其他配置操作，请稍后重试') from None
                    time.sleep(0.05)
            yield

    def source_path(self, identity):
        if not isinstance(identity, str) or not ID.fullmatch(identity):
            raise ValueError('档案标识无效')
        return self.root / (identity + '.yaml')

    def check_source(self, source, validate=True):
        if not isinstance(source, str) or not 0 < len(source.encode()) <= LIMIT:
            raise ValueError('配置须为不超过 8 MiB 的 YAML 文本')
        try:
            # Limit parsed graph traversal and reject cycles before the legacy
            # renderer copies the graph. Ordinary YAML aliases remain supported.
            data = self.legacy.source_config(source)
            stack, seen, active, count = [(data, False, 0)], set(), set(), 0
            while stack:
                obj, exiting, depth = stack.pop()
                if exiting:
                    active.remove(id(obj))
                    continue
                count += 1
                if count > 100000 or depth > 64:
                    raise ValueError()
                if isinstance(obj, (dict, list)):
                    if id(obj) in active:
                        raise ValueError()
                    if id(obj) in seen:
                        continue
                    seen.add(id(obj))
                    active.add(id(obj))
                    stack.append((obj, True, depth))
                    stack.extend((v, False, depth + 1) for v in (obj.values() if isinstance(obj, dict) else obj))
            nodes = data.get('proxies') or []
            if not isinstance(nodes, list) or len(nodes) > MAX_NODES:
                raise ValueError()
            if validate:
                with self.legacy_lock():
                    self.legacy.validate(self.legacy.render(source, self.legacy.load_state()))
        except Exception:
            raise ValueError('Mihomo 配置校验失败；原档案保留。检查 YAML、provider 路径与 GEO 文件') from None
        return len(nodes)

    def index(self):
        path = self.root / 'index.json'
        if path.exists():
            if path.stat().st_size > 512 * 1024:
                raise ValueError('档案索引超过预算')
            data = json.loads(path.read_text())
            if not isinstance(data, dict) or not isinstance(data.get('items'), list) or len(data['items']) > MAX_PROFILES:
                raise ValueError('档案索引无效')
            return data
        data = {'activeId': None, 'items': []}
        path = self.legacy.ROOT / 'source.yaml'
        if path.exists():
            if not 0 < path.stat().st_size <= LIMIT:
                raise ValueError('现有配置超过档案预算')
            source = path.read_text()
            identity = secrets.token_hex(12)
            subscription = self.legacy.load_state().get('subscription') or {}
            url = subscription.get('url', '')
            try:
                url = subscription_url(url)
            except ValueError:
                url = ''
            item = self.item(identity, '当前配置', source, url, None, self.check_source(source, False))
            atomic(self.source_path(identity), source.encode())
            data = {'activeId': identity, 'items': [item]}
        atomic(self.root / 'index.json', data)
        return data

    def item(self, identity, name, source, url, usage, count):
        return dict(id=identity, name=name, kind='url' if url else 'file', url=url,
                    sourceHost=source_host(url) if url else '', updatedAt=int(time.time()),
                    nodeCount=count, usage=usage, size=len(source.encode()),
                    digest=hashlib.sha256(source.encode()).hexdigest())

    def view(self, data):
        fields = ('id', 'name', 'kind', 'sourceHost', 'updatedAt', 'nodeCount', 'usage')
        return dict(activeId=data['activeId'], items=[{k: item.get(k) for k in fields} for item in data['items']],
                    maxProfiles=MAX_PROFILES, maxBytes=MAX_BYTES, usedBytes=sum(i['size'] for i in data['items']))

    def find(self, data, identity):
        self.source_path(identity)
        for item in data['items']:
            if item['id'] == identity:
                return item
        raise ValueError('档案不存在')

    def activate(self, item, source):
        if (self.legacy.ROOT / 'pending.json').exists():
            raise ValueError('TUN 正等待外部 SSH 验证，请完成或关闭 TUN 后切换配置')
        subscription = {'url': item['url'], 'user_agent': 'clash-verge/v2.4.2'} if item.get('url') else None
        # The legacy import validates, preserves all protected flags, and rolls
        # back state/config/source/service together on any apply failure.
        self.clash({'action': 'import', 'source': source, 'subscription': subscription})

    def profiles(self, req):
        data = self.index()
        action = req['action']
        if action == 'profile-list':
            return self.view(data)
        if action == 'profile-import':
            if len(data['items']) >= MAX_PROFILES:
                raise ValueError('最多保存 20 个订阅档案')
            name = profile_name(req.get('name'))
            url, source = req.get('url'), req.get('source')
            if bool(url) == bool(source):
                raise ValueError('订阅地址与 YAML 内容须且只能填写一项')
            usage = None
            if url:
                url = subscription_url(url)
                source, usage = self.downloader(url)
            else:
                url = ''
            count = self.check_source(source)
            if sum(i['size'] for i in data['items']) + len(source.encode()) > MAX_BYTES:
                raise ValueError('档案总容量不能超过 32 MiB')
            identity = secrets.token_hex(12)
            item = self.item(identity, name, source, url, usage, count)
            atomic(self.source_path(identity), source.encode())
            data['items'].append(item)
            try:
                atomic(self.root / 'index.json', data)
            except Exception:
                self.source_path(identity).unlink(missing_ok=True)
                raise
            return self.view(data)
        item = self.find(data, req.get('id'))
        if action == 'profile-rename':
            item['name'] = profile_name(req.get('name'))
        elif action == 'profile-remove':
            if data['activeId'] == item['id']:
                raise ValueError('不能删除当前启用档案，请先切换到其他档案')
            data['items'].remove(item)
        elif action in ('profile-activate', 'profile-update'):
            old = copy.deepcopy(data)
            previous_source = self.source_path(item['id']).read_bytes()
            source = previous_source.decode()
            should_activate = action == 'profile-activate' or data['activeId'] == item['id']
            if action == 'profile-update':
                if item['kind'] != 'url':
                    raise ValueError('YAML 文件档案没有订阅地址，请重新导入文件')
                source, usage = self.downloader(subscription_url(item['url']))
                count = self.check_source(source, not should_activate)
                if sum(i['size'] for i in data['items']) - item['size'] + len(source.encode()) > MAX_BYTES:
                    raise ValueError('档案总容量不能超过 32 MiB')
                item.update(self.item(item['id'], item['name'], source, item['url'], usage, count))
            if should_activate:
                # Stage durable metadata before applying. The helper's exclusive
                # proxy lock hides this transaction from all profile readers.
                data['activeId'] = item['id']
            atomic(self.source_path(item['id']), source.encode())
            try:
                atomic(self.root / 'index.json', data)
                if should_activate:
                    self.activate(item, source)
            except Exception:
                atomic(self.source_path(item['id']), previous_source)
                atomic(self.root / 'index.json', old)
                raise
            return self.view(data)
        else:
            raise ValueError('不支持的订阅档案操作')
        atomic(self.root / 'index.json', data)
        if action == 'profile-remove':
            self.source_path(item['id']).unlink(missing_ok=True)
        return self.view(data)

    def proxy_map(self):
        state = self.legacy.load_state()
        if not self.legacy.active():
            return state, {}
        try:
            proxies = self.legacy.api(state, '/proxies').get('proxies', {})
        except Exception:
            raise ValueError('Mihomo 控制接口不可用，请检查服务状态') from None
        if not isinstance(proxies, dict) or len(proxies) > MAX_NODES * 2:
            raise ValueError('节点列表超过面板预算')
        groups = [obj for obj in proxies.values() if isinstance(obj, dict) and 'all' in obj]
        if (any(not isinstance(obj, dict) for obj in proxies.values()) or len(groups) > 128 or
                any(not isinstance(g['all'], list) or any(not isinstance(n, str) for n in g['all']) for g in groups) or
                sum(len(g['all']) for g in groups) > 16384):
            raise ValueError('策略组拓扑超过面板预算或格式无效')
        return state, proxies

    def paths(self, proxies, root):
        # One traversal per candidate group, rather than one per group x node.
        # Breadth first avoids cycles and prefers direct member selection.
        queue, seen, paths = deque([(root, [])]), set(), {}
        while queue:
            group, path = queue.popleft()
            if group in seen or len(path) >= 20:
                continue
            seen.add(group)
            obj = proxies.get(group, {})
            if obj.get('type') not in SELECTABLE:
                continue
            for member in obj.get('all', [])[:MAX_NODES]:
                next_path = path + [(group, member)]
                if isinstance(member, str) and member in proxies and 'all' in proxies[member]:
                    queue.append((member, next_path))
                elif member in proxies and member not in BUILTINS:
                    paths.setdefault(member, next_path)
        return paths

    def path(self, proxies, root, node):
        return self.paths(proxies, root).get(node)

    def selection_root(self, state, proxies):
        if state.get('mode') == 'global' and proxies.get('GLOBAL', {}).get('type') in SELECTABLE:
            return 'GLOBAL'
        groups = [name for name, obj in proxies.items() if name != 'GLOBAL' and obj.get('type') in SELECTABLE]
        if not groups:
            # GLOBAL has no effect on rule-mode traffic. Do not present a
            # successful selection that would leave the real rule exit unchanged.
            return None
        # Real subscription roots normally have the largest reachable leaf set.
        # Known neutral root names break ties; application-specific groups do not.
        preferred = {'节点选择', '代理选择', 'PROXY', 'Proxy', '🚀 节点选择', '代理', '🔰 节点选择'}
        return max(groups, key=lambda g: (len(self.paths(proxies, g)), g in preferred, proxies[g].get('type') == 'Selector', -len(g), g))

    def nodes(self):
        state, proxies = self.proxy_map()
        root = self.selection_root(state, proxies)
        reachable = self.paths(proxies, root) if root else {}
        current, seen = root, set()
        while current in proxies and 'all' in proxies[current] and current not in seen:
            seen.add(current)
            current = proxies[current].get('now')
        selected = current if current in proxies and current not in BUILTINS and 'all' not in proxies[current] else None
        items = []
        for name, obj in proxies.items():
            if name in BUILTINS or obj.get('type') in ('Direct', 'Reject', 'RejectDrop', 'Compatible', 'Pass', 'DNS') or 'all' in obj or not isinstance(name, str) or len(name) > 512:
                continue
            history = obj.get('history') or []
            delay = history[-1].get('delay') if history and isinstance(history[-1], dict) else None
            if not isinstance(delay, (int, float)) or isinstance(delay, bool) or delay <= 0:
                delay = None
            items.append(dict(name=name, type=obj.get('type', ''), selected=name == selected,
                              selectable=name in reachable, delay=delay,
                              alive=obj.get('alive') if isinstance(obj.get('alive'), bool) else None))
        if len(items) > MAX_NODES:
            raise ValueError('节点数量超过 2048 个')
        items.sort(key=lambda i: i['name'].casefold())
        return dict(running=bool(proxies), mode=state.get('mode', 'rule'), selected=selected,
                    selectionGroup=root, manualAvailable=bool(root), items=items,
                    note='手动选择作用于主要出口；规则模式保留订阅分流规则。自动/回退组仍可能在节点离线时回退。')

    def select(self, node):
        if not isinstance(node, str) or not 0 < len(node) <= 512:
            raise ValueError('节点名称无效')
        with self.legacy_lock():
            state, proxies = self.proxy_map()
            if node in BUILTINS or node not in proxies or 'all' in proxies[node]:
                raise ValueError('节点不存在')
            root = self.selection_root(state, proxies)
            path = self.path(proxies, root, node) if root else None
            if not path:
                raise ValueError('当前配置没有通向该节点的可手动选择出口')
            changed, selections = [], copy.deepcopy(state.get('selections', {}))
            try:
                for group, member in reversed(path):
                    prior = proxies[group].get('fixed') if proxies[group].get('type') != 'Selector' else proxies[group].get('now')
                    self.legacy.api(state, '/proxies/' + urllib.parse.quote(group, safe=''), 'PUT', {'name': member})
                    changed.append((group, prior))
                    if proxies[group].get('type') == 'Selector':
                        state.setdefault('selections', {})[group] = member
                # A URLTest/Fallback group may refuse to use an offline fixed
                # member. Verify its resolved leaf before reporting success.
                fresh = self.legacy.api(state, '/proxies').get('proxies', {})
                current, seen = root, set()
                while current in fresh and 'all' in fresh[current] and current not in seen:
                    seen.add(current)
                    current = fresh[current].get('now')
                if current != node:
                    raise ValueError()
                self.legacy.save_state(state)
            except Exception:
                for group, prior in reversed(changed):
                    try:
                        endpoint = '/proxies/' + urllib.parse.quote(group, safe='')
                        self.legacy.api(state, endpoint, 'PUT' if prior else 'DELETE', {'name': prior} if prior else None)
                    except Exception:
                        pass
                state['selections'] = selections
                raise ValueError('节点切换失败，请刷新检查当前出口') from None
        return self.nodes()

    def delay(self, node):
        state, proxies = self.proxy_map()
        if not isinstance(node, str) or not 0 < len(node) <= 512 or node in BUILTINS or node not in proxies or 'all' in proxies[node]:
            raise ValueError('节点不存在或代理未运行')
        endpoint = '/proxies/' + urllib.parse.quote(node, safe='') + '/delay?url=https%3A%2F%2Fwww.gstatic.com%2Fgenerate_204&timeout=5000'
        try:
            result = self.legacy.api(state, endpoint, timeout=8)
            delay = result.get('delay')
            if not isinstance(delay, (int, float)) or isinstance(delay, bool) or delay <= 0:
                raise ValueError()
        except Exception:
            raise ValueError('节点测速超时或连接失败') from None
        return dict(node=node, delay=delay)


def handle(req, clash):
    manager = Manager(clash)
    action = req.get('action')
    if action.startswith('profile-'):
        return manager.profiles(req)
    if action == 'nodes':
        return manager.nodes()
    if action == 'node-select':
        return manager.select(req.get('node'))
    if action == 'node-delay':
        return manager.delay(req.get('node'))
    raise ValueError('不支持的代理操作')
