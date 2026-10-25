#!/bin/sh
# Publish each platform's independent project source to its own global skill.
set -eu
skill_parent=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
project_root=$(CDPATH= cd -- "$skill_parent/.." && pwd)
skill_selection=all
case "$#" in
    0) ;;
    1)
        if [ "$1" = '--help' ] || [ "$1" = '-h' ]; then
            printf '用法：%s [--target gpt|claude|all]\n' "$0"
            exit 0
        fi
        printf '用法：%s [--target gpt|claude|all]\n' "$0" >&2
        exit 2
        ;;
    2)
        if [ "$1" != '--target' ]; then
            printf '参数必须是 --target gpt|claude|all\n' >&2
            exit 2
        fi
        skill_selection=$2
        ;;
    *) printf '参数过多\n' >&2; exit 2 ;;
esac
case "$skill_selection" in
    all) skill_platforms='gpt claude' ;;
    gpt|claude) skill_platforms=$skill_selection ;;
    *) printf '未知平台：%s（可选 gpt、claude、all）\n' "$skill_selection" >&2; exit 2 ;;
esac

# Preflight every selected destination before publishing either platform.
for skill_platform in $skill_platforms; do
    skill_source="$skill_parent/$skill_platform/rock5bplus"
    case "$skill_platform" in
        gpt) skill_target="$HOME/.codex/skills/rock5bplus" ;;
        claude) skill_target="$HOME/.claude/skills/rock5bplus" ;;
    esac
    if [ ! -f "$skill_source/SKILL.md" ] || [ -L "$skill_source" ]; then
        printf '源目录缺少 SKILL.md 或为符号链接：%s\n' "$skill_source" >&2
        exit 1
    fi
    python3 "$skill_source/scripts/locate-project.py" --root "$project_root" >/dev/null
    if [ -L "$skill_target" ]; then
        printf '目标是符号链接，请先核实用途：%s\n' "$skill_target" >&2
        exit 1
    fi
done
for skill_platform in $skill_platforms; do
    skill_source="$skill_parent/$skill_platform/rock5bplus"
    case "$skill_platform" in
        gpt) skill_target="$HOME/.codex/skills/rock5bplus" ;;
        claude) skill_target="$HOME/.claude/skills/rock5bplus" ;;
    esac
    mkdir -p "$skill_target"
    rsync -a --delete "$skill_source/" "$skill_target/"
    # No local-project path is cached in the global skill installation.
    diff -rq "$skill_source" "$skill_target"
    printf '已同步并核对 %s：%s\n' "$skill_platform" "$skill_target"
done
