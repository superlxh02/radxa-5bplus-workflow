#!/usr/bin/env python3
"""Find the workflow checkout, or tell the calling AI to ask for its path."""
from __future__ import annotations

import argparse
from collections import deque
import json
import os
from pathlib import Path
import re
import sys


REPOSITORY_URL = 'https://github.com/superlxh02/radxa-5bplus-workflow'
DEFAULT_CLONE_NAME = 'radxa-5bplus-workflow'
MAX_SEARCH_DEPTH = 10
SKIP_DIRECTORIES = {
    '.git', '.hg', '.svn', '.cache', '.npm', '.cargo', '.rustup', '.private',
    '.rkdev', '.secrets', '.venv', 'node_modules', 'backup', '__pycache__',
    'target', 'build', 'dist', 'venv', 'official_information',
}
REQUIRED_FILES = (
    'readme.md', 'operation-cli/go.mod', 'operation-cli/build.sh',
    'skills/gpt/rock5bplus/SKILL.md', 'skills/claude/rock5bplus/SKILL.md',
)
ASK_MESSAGE = (
    '使用 AI 弹窗询问项目路径；用户说本地没有后，另问是否同意从 GitHub clone。'
    '未明确同意不得克隆；定位脚本本身不会弹窗、联网、克隆或创建 backup。'
)


class LocationError(ValueError):
    def __init__(self, message, reason='not_found', candidates=(), incomplete=()):
        super().__init__(message)
        self.reason = reason
        self.candidates = [str(path) for path in candidates]
        self.incomplete = list(incomplete)

    def payload(self, user_home=None):
        user_home = normalized(user_home if user_home is not None else Path.home())
        return {
            'action': 'ask_path', 'reason': self.reason,
            'message': str(self) + '\n' + ASK_MESSAGE,
            'repository_url': REPOSITORY_URL,
            'default_clone_dir': str(user_home / '.local' / DEFAULT_CLONE_NAME),
            'candidates': self.candidates, 'incomplete': self.incomplete[:8],
        }


def is_project(path):
    """Confirm structure; accept a renamed directory or the previous project name."""
    try:
        path = Path(path)
        if not path.is_dir() or not all((path / name).is_file() for name in REQUIRED_FILES):
            return False
        if not (path / 'operation-cli/internal/remote').is_dir():
            return False
        return re.search(r'^\s*module\s+radxa-tools\s*$',
                         (path / 'operation-cli/go.mod').read_text(), re.MULTILINE) is not None
    except (OSError, UnicodeError):
        return False


def normalized(value):
    return Path(value).expanduser().resolve()


def confirmed(path, source):
    return {'root': str(path), 'backup_dir': str(path / 'backup/data'),
            'cli_dir': str(path / 'operation-cli/bin'), 'source': source}


def eligible(entry):
    # In particular, .local must remain searchable: it is the optional clone parent.
    return (entry.name not in SKIP_DIRECTORIES and not entry.is_symlink()
            and entry.is_dir(follow_symlinks=False))


def search(roots, max_depth, max_dirs):
    queue = deque((root, 0) for root in roots)
    seen, matches, incomplete = set(), set(), []
    while queue:
        directory, depth = queue.popleft()
        if directory in seen:
            continue
        if len(seen) >= max_dirs:
            incomplete.append('达到目录扫描预算 --max-dirs，尚有目录未检查')
            break
        seen.add(directory)
        if is_project(directory):
            matches.add(directory)
        # Depth is the defined search scope, not evidence of an incomplete search.
        # A root at depth 10 is checked; no children at depth 11 are entered.
        if depth >= max_depth:
            continue
        try:
            with os.scandir(directory) as entries:
                children = sorted((entry for entry in entries if eligible(entry)),
                                  key=lambda entry: entry.name)
        except OSError as error:
            incomplete.append(str(directory) + ': ' + str(error))
            continue
        queue.extend((Path(entry.path), depth + 1) for entry in children)
    return matches, incomplete


def locate(args, current_dir=None, user_home=None):
    current_dir = normalized(current_dir if current_dir is not None else Path.cwd())
    user_home = normalized(user_home if user_home is not None else Path.home())
    if not 0 <= args.max_depth <= MAX_SEARCH_DEPTH:
        raise LocationError('搜索最多允许到 home 下 10 层；超过范围应询问用户路径。',
                            reason='invalid_depth')
    if args.max_dirs < 1:
        raise LocationError('--max-dirs 必须为正整数。', reason='invalid_budget')
    if args.root is not None:
        candidate = normalized(args.root)
        if not is_project(candidate):
            raise LocationError('用户指定路径不是完整的 ROCK 5B+ workflow 项目: ' + str(candidate),
                                reason='invalid_root')
        return confirmed(candidate, 'explicit')

    explicit_search = bool(args.search_root)
    if not explicit_search:
        for candidate in (current_dir, *current_dir.parents):
            if is_project(candidate):
                return confirmed(candidate, 'cwd')

    # No environment override or cached location can outrank current task context.
    roots = list(dict.fromkeys(normalized(path) for path in (args.search_root or [user_home])))
    for root in roots:
        if not root.is_dir():
            raise LocationError('搜索目录不存在或不是目录: ' + str(root),
                                reason='invalid_search_root')
    matches, incomplete = search(roots, args.max_depth, args.max_dirs)
    ordered = sorted(matches, key=str)
    if incomplete:
        raise LocationError('搜索因权限或预算限制未完整结束，不能确定应使用的项目。',
                            reason='incomplete_search', candidates=ordered, incomplete=incomplete)
    if len(ordered) > 1:
        raise LocationError('在搜索范围内找到多个候选项目，必须询问用户选择。',
                            reason='multiple_candidates', candidates=ordered)
    if not ordered:
        raise LocationError('当前目录与 home 下最多 10 层内未找到完整的 workflow 项目。',
                            reason='not_found')
    return confirmed(ordered[0], 'search')


def parser():
    value = argparse.ArgumentParser(description=__doc__)
    value.add_argument('--root', help='使用用户明确给出的项目根目录，并验证结构')
    value.add_argument('--search-root', action='append', help='高级：手动指定搜索范围，可重复；默认用户 home')
    value.add_argument('--hint-file', type=Path, help='兼容旧参数；不读取，不参与搜索或候选选择')
    value.add_argument('--max-depth', type=int, default=MAX_SEARCH_DEPTH,
                       help='搜索层数，默认 10，不能超过 10；搜索根深度为 0')
    value.add_argument('--max-dirs', type=int, default=20000, help='异常停机目录预算，默认 20000')
    value.add_argument('--json', action='store_true', help='JSON 成功结果；失败为 action=ask_path')
    return value


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = locate(args)
    except (LocationError, OSError, RuntimeError) as error:
        if not isinstance(error, LocationError):
            error = LocationError('定位异常: ' + str(error), reason='search_error')
        message = json.dumps(error.payload(), ensure_ascii=False)
        print(message, file=sys.stderr)
        if args.json:
            print(message)
        return 2
    print(json.dumps(result, ensure_ascii=False) if args.json else result['root'])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
