#!/usr/bin/env python3
"""Add the Work Tracker hooks to Claude Code (~/.claude/settings.json) and Codex (~/.codex/hooks.json).

Safe to run again: old wt_hook entries are replaced, every other setting is kept.
    python3 install_hooks.py [--remove]
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

HOME = Path.home()
CMD = '"$HOME/work-tracker/.venv/bin/python" "$HOME/work-tracker/tools/wt_hook.py" '
ALLOW = ['Bash(wt list *)', 'Bash(wt add *)', 'Bash(wt set *)', 'Bash(wt log *)']
TARGETS = [('Claude Code', HOME / '.claude' / 'settings.json', True),
           ('Codex', HOME / '.codex' / 'hooks.json', False)]


def ours(group: dict) -> bool:
    return any('wt_hook.py' in str(h.get('command', '')) for h in group.get('hooks') or [])


def merge(data: dict, remove: bool, claude: bool) -> dict:
    hooks = data.setdefault('hooks', {})
    for event in ('SessionStart', 'Stop'):
        hooks[event] = [g for g in hooks.get(event) or [] if not ours(g)]
    if not remove:
        hooks['SessionStart'].append({'matcher': 'startup|resume|clear|compact', 'hooks': [
            {'type': 'command', 'command': CMD + 'start', 'timeout': 30}]})
        hooks['Stop'].append({'hooks': [{'type': 'command', 'command': CMD + 'stop', 'timeout': 30}]})
        if claude:
            allow = data.setdefault('permissions', {}).setdefault('allow', [])
            allow += [a for a in ALLOW if a not in allow]
    for event in ('SessionStart', 'Stop'):
        if not hooks[event]:
            del hooks[event]
    return data


def main() -> int:
    remove = '--remove' in sys.argv[1:]
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    for name, path, claude in TARGETS:
        if not path.parent.exists():
            print(f'{name}: not installed on this PC ({path.parent} missing), skipped')
            continue
        data = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        new = merge(json.loads(json.dumps(data)), remove, claude)
        if new == data:
            print(f'{name}: already up to date ({path})')
            continue
        if path.exists():
            shutil.copy2(path, path.with_name(f'{path.name}.bak-{stamp}'))
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(new, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        if path.exists():
            shutil.copymode(path, tmp)
        os.replace(tmp, path)
        print(f'{name}: hooks {"removed from" if remove else "written to"} {path} (backup .bak-{stamp})')
    if not remove:
        print('Codex: open codex, type /hooks and trust the 2 work-tracker hooks (Codex skips new hooks until then).')
    return 0


if __name__ == '__main__':
    sys.exit(main())
