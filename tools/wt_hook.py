#!/usr/bin/env python3
"""Work Tracker hooks for Claude Code and Codex (both use the same hook JSON).

    wt_hook.py start   SessionStart: put the open tasks (and, once a day, the stale ones) into the agent's context
    wt_hook.py stop    Stop: if the session changed something after its last `wt` update, send the agent back once
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
import threading
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wt

HOME = str(Path.home())
STALE_DAYS = 7
MAX_RECENT = 25
MAX_STALE = 25
VERIFY_FROM = 80
REVIEW_FILE = wt.CONF / 'review-asked'
LOAD_TIMEOUT = 20

SCRATCH = ('/tmp/', '/var/tmp/', '/dev/', '/proc/', f'{HOME}/.claude/projects/', f'{HOME}/.claude/plans/',
           f'{HOME}/.claude/todos/', f'{HOME}/.cache/', f'{HOME}/.codex/sessions/', f'{HOME}/.codex/tmp/',
           f'{HOME}/prompts/', '/mnt/c/Windows/Temp/')
WIN_TEMP = re.compile(r'^/mnt/[a-z]/Users/[^/]+/AppData/Local/Temp/')

WT_CALL = re.compile(r'(?:^|[;&|(`]|\$\()\s*(?:[\w./~-]*/)?wt\s+(?:set|add|log)\b', re.M)
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n\s*\2\b", re.S)
ANYWHERE = [re.compile(p, re.I | re.M) for p in (
    r'(?:^|[;&|(])\s*git\b[^;&|\n]*\b(commit|push|merge|rebase|cherry-pick|revert|reset|restore|stash\s+pop)\b',
    r'\b(pip3?|uv|npm|pnpm|yarn|apt(-get)?|brew|winget|choco)\s+(install|add|remove|uninstall|tool\s+install)\b',
    r'\b(schtasks(\.exe)?\s+/(create|change|delete|run|end)|Register-ScheduledTask|Set-ScheduledTask|'
    r'Unregister-ScheduledTask|Start-ScheduledTask|systemctl\s+(start|stop|restart|enable|disable))\b',
    r'(?:^|[;&|(])\s*crontab\s+(?!-l\b)\S',
    r'\b(insert\s+into|delete\s+from|alter\s+(table|system|role|view)|create\s+(or\s+replace\s+)?(table|view|index|role|'
    r'schema|function|materialized)|drop\s+(table|view|index|role|schema|function|materialized)|truncate\s+table|'
    r'grant\s+\w+\s+on|refresh\s+materialized|update\s+[\w."]+\s+set)\b',
    r'\b(python3?|bash|sh|uv\s+run(\s+python3?)?)\s+(-\S+\s+)*\S*(run_pipeline\.sh|pipeline\.py|refresh_signal\.py|'
    r'gateway_password\.py|daily_page\.py)\b',
    r'(?:^|[;&|(])\s*(\S*/)?run_pipeline\.sh\b',
    r'\bgh\s+(repo\s+create|pr\s+(create|merge)|release\s+create|api\b[^\n]*-X\s*(PUT|POST|PATCH|DELETE))',
)]
SEP = {';', '&&', '||', '|', '&', '(', ')', '|&'}
REDIR = {'>', '>>', '>|', '&>', '&>>'}
LAST_ARG = {'cp', 'rsync', 'ln', 'install', 'Copy-Item', 'Move-Item'}
ALL_ARGS = {'mv', 'rm', 'rmdir', 'mkdir', 'touch', 'truncate', 'tee', 'unzip', 'Remove-Item', 'New-Item',
            'Set-Content', 'Out-File', 'Add-Content'}
SKIP_FIRST = {'chmod', 'chown', 'sed', 'perl'}
PREFIX = {'sudo', 'command', 'nohup', 'time', 'env', 'exec'}
WRITE_TOOLS = ('Edit', 'Write', 'NotebookEdit', 'MultiEdit')
MCP_WRITE = re.compile(r'(publish|create|update|delete|edit|write|upload|reply|resolve|batch|copy|pin)', re.I)
OP_WRITE = re.compile(r'^(create|update|delete|rename|set|add|remove|move|import|refresh|deploy|apply|execute)', re.I)
STOP_STATE = Path(os.environ.get('XDG_CACHE_HOME', f'{HOME}/.cache')) / 'work-tracker' / 'stop'


def days_since(iso: str | None, today: date) -> int:
    if not iso:
        return 9999
    try:
        return (today - date.fromisoformat(iso[:10])).days
    except ValueError:
        return 9999


def last_change(it: dict) -> str:
    dates = [e['d'] for e in it.get('log') or []]
    upd = (it.get('updated') or '')[:10]
    return max(dates + ([upd] if upd else []), default='')


def row(it: dict) -> str:
    proj = f"[{it['project']}] " if it.get('project') else ''
    verify = ''
    notes = [n for n in (it.get('notes') or '').splitlines() if 'verify:' in n.lower()]
    if notes:
        verify = f"  <{notes[-1].strip()}>"
    return f"- {wt.short(it)} {it['status']} {it['progress']}% {proj}{it['title']} (last change {last_change(it)}){verify}"


def load_with_timeout() -> dict:
    box: dict = {}

    def run():
        try:
            box['state'] = wt.load()
        except Exception as e:
            box['error'] = str(e)
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(LOAD_TIMEOUT)
    if 'state' in box:
        return box['state']
    raise wt.WtError(box.get('error') or f'no answer from GitHub within {LOAD_TIMEOUT} s')


def review_due(source: str, today: str) -> bool:
    if source not in ('startup', 'clear'):
        return False
    try:
        return REVIEW_FILE.read_text(encoding='utf-8').strip() != today
    except FileNotFoundError:
        return True


def mark_reviewed(today: str) -> None:
    try:
        wt.CONF.mkdir(parents=True, exist_ok=True)
        REVIEW_FILE.write_text(today + '\n', encoding='utf-8')
    except OSError:
        pass


def start_context(state: dict, source: str, today: date) -> str:
    open_items = [i for i in state['items'] if i['status'] in ('todo', 'doing')]
    age = {i['id']: days_since(last_change(i), today) for i in open_items}
    active = sorted((i for i in open_items if age[i['id']] < STALE_DAYS), key=last_change, reverse=True)[:MAX_RECENT]
    stale = sorted((i for i in open_items if age[i['id']] >= STALE_DAYS), key=last_change)
    waiting = [i for i in active if i['status'] == 'doing' and i['progress'] >= VERIFY_FROM]
    out = ['Work Tracker (from the wt hook; rules: "Work tracker" section of your instructions).']
    if active:
        out.append(f'Open tasks changed in the last {STALE_DAYS} days. Work that continues one of these goes on that '
                   'task, not a new one:')
        out += [row(i) for i in active]
    if waiting:
        out.append(f'Waiting for verification (doing, {VERIFY_FROM}%+): ' + ', '.join(wt.short(i) for i in waiting) +
                   '. When this session sees one verified (its check passed, or the user says it works), mark it '
                   '`wt set <id> --status done --on <day it was verified>`.')
    if stale and review_due(source, today.isoformat()):
        out.append(f'Daily review: {len(stale)} open tasks have had no change for {STALE_DAYS}+ days. Once in this '
                   "session, without delaying the user's request (the end of your first reply is fine), ask the user "
                   'in ONE message: a numbered list with your best guess for each (done / keep / drop) from memory '
                   'notes and git. Apply the answers: done -> `wt set <id> --status done --on <day it finished>`; '
                   'drop -> `wt set <id> --status postponed --note "dropped"`; keep -> `wt set <id> --note "still open"`.')
        out += [row(i) for i in stale[:MAX_STALE]]
        if len(stale) > MAX_STALE:
            out.append(f'- ... and {len(stale) - MAX_STALE} more (`wt list`)')
        mark_reviewed(today.isoformat())
    elif stale:
        out.append(f'{len(stale)} older open tasks are not listed: before any `wt add`, check `wt list -q "<words>"`.')
    return '\n'.join(out)


def cmd_start(inp: dict) -> dict:
    try:
        text = start_context(load_with_timeout(), inp.get('source') or 'startup', date.today())
    except Exception as e:
        text = (f'Work Tracker: could not read the board right now ({str(e)[:200]}). The tracker rule still applies; '
                'if `wt` keeps failing, say so in one line.')
    return {'hookSpecificOutput': {'hookEventName': 'SessionStart', 'additionalContext': text}}


def scratch(path: str, cwd: str) -> bool:
    p = path.strip('\'"')
    if p.startswith('file://'):
        p = p[7:]
    p = os.path.expanduser(p.replace('$HOME', HOME))
    if not p.startswith('/'):
        p = os.path.join(cwd or HOME, p)
    p = os.path.normpath(p)
    return any((p + '/').startswith(s) for s in SCRATCH) or bool(WIN_TEMP.match(p + '/'))


def segments(body: str):
    lex = shlex.shlex(body.replace('\\\n', ' '), posix=True, punctuation_chars=';&|()<>\n')
    lex.whitespace = ' \t\r'
    lex.whitespace_split = True
    lex.commenters = '#'
    try:
        tokens = list(lex)
    except ValueError:
        tokens = body.split()
    seg: list[str] = []
    for t in tokens:
        if t in SEP or set(t) <= {'\n', ';', '&', '|'}:
            if seg:
                yield seg
            seg = []
        else:
            seg.append(t)
    if seg:
        yield seg


def write_targets(seg: list[str]) -> tuple[list[str], str | None]:
    targets, words = [], []
    i = 0
    while i < len(seg):
        t = seg[i]
        if t in REDIR or (t.isdigit() and i + 1 < len(seg) and seg[i + 1] in REDIR):
            if t.isdigit():
                i += 1
            nxt = seg[i + 1] if i + 1 < len(seg) else ''
            if nxt and not nxt.startswith('&') and nxt != '/dev/null':
                targets.append(nxt)
            i += 2
            continue
        if t in ('<', '<<', '<<<'):
            i += 2
            continue
        words.append(t)
        i += 1
    while words and (words[0] in PREFIX or re.match(r'^\w+=', words[0])):
        words.pop(0)
    if not words:
        return targets, None
    verb, args = os.path.basename(words[0]), [w for w in words[1:] if not w.startswith('-')]
    if verb == 'cd':
        return targets, (args[0] if args else HOME)
    if verb == 'sed' and not any(w.startswith('-i') or w == '--in-place' for w in words[1:]):
        return targets, None
    if verb == 'perl' and not any(w.startswith('-') and 'i' in w for w in words[1:]):
        return targets, None
    if verb == 'unzip' and any(w in ('-l', '-t', '-v', '-Z', '-z') for w in words[1:]):
        return targets, None
    if verb == 'tar' and not any(w.lstrip('-').startswith('x') or w == '--extract' for w in words[1:2]):
        return targets, None
    if verb in LAST_ARG and args:
        targets.append(args[-1])
    elif verb in ALL_ARGS:
        targets += args or ['.']
    elif verb in SKIP_FIRST:
        targets += args[1:]
    elif verb == 'tar':
        targets.append('.')
    return targets, None


def expand(word: str, env: dict) -> str:
    return re.sub(r'\$\{?(\w+)\}?', lambda m: env.get(m.group(1), m.group(0)), word)


def command_change(cmd: str, cwd: str) -> bool:
    body = HEREDOC.sub(' ', cmd)
    if any(r.search(body) for r in ANYWHERE):
        return True
    env = {'HOME': HOME}
    for seg in segments(body):
        seg = [expand(w, env) for w in seg]
        if all(re.match(r'^\w+=', w) for w in seg):
            env.update(w.split('=', 1) for w in seg)
            continue
        targets, new_cwd = write_targets(seg)
        if new_cwd:
            cwd = new_cwd if new_cwd.startswith(('/', '~', '$HOME')) else os.path.join(cwd or HOME, new_cwd)
            cwd = os.path.expanduser(cwd.replace('$HOME', HOME))
        if any(not scratch(t, cwd) for t in targets):
            return True
    return False


def short_cmd(cmd: str) -> str:
    first = HEREDOC.sub(' ', cmd).strip().splitlines()[0] if cmd.strip() else ''
    return 'ran: ' + (first[:100] + ('...' if len(first) > 100 else ''))


def mcp_write(tool: str, args: dict) -> bool:
    if tool.endswith('operations'):
        return bool(OP_WRITE.match(str(args.get('operation') or '')))
    return bool(MCP_WRITE.search(tool))


def claude_events(path: str):
    with open(path, encoding='utf-8', errors='replace') as f:
        for raw in f:
            if '"tool_use"' not in raw:
                continue
            try:
                o = json.loads(raw)
            except ValueError:
                continue
            if o.get('type') != 'assistant' or o.get('isSidechain'):
                continue
            cwd = o.get('cwd') or HOME
            for b in (o.get('message') or {}).get('content') or []:
                if not isinstance(b, dict) or b.get('type') != 'tool_use':
                    continue
                name, args = b.get('name') or '', b.get('input') or {}
                if name == 'Bash':
                    yield 'cmd', args.get('command') or '', cwd
                elif name in WRITE_TOOLS:
                    yield 'file', args.get('file_path') or args.get('notebook_path') or '', cwd
                elif name.startswith('mcp__') and mcp_write(name.split('__')[-1], args):
                    yield 'tool', name, cwd


def codex_events(path: str):
    with open(path, encoding='utf-8', errors='replace') as f:
        for raw in f:
            if '"item_completed"' not in raw:
                continue
            try:
                item = json.loads(raw).get('payload', {}).get('item') or {}
            except ValueError:
                continue
            cwd = str(item.get('cwd') or HOME).replace('file://', '')
            if item.get('type') == 'CommandExecution':
                c = item.get('command')
                yield 'cmd', (c[-1] if isinstance(c, list) and c else str(c or '')), cwd
            elif item.get('type') == 'FileChange':
                for p in (item.get('changes') or {}):
                    yield 'file', p, cwd
            elif item.get('type') == 'McpToolCall' and item.get('readOnlyHint') is not True and \
                    mcp_write(str(item.get('tool') or ''), item.get('arguments') or {}):
                yield 'tool', str(item.get('tool')), cwd


def is_codex(path: str) -> bool:
    with open(path, encoding='utf-8', errors='replace') as f:
        first = f.readline()
    try:
        return json.loads(first).get('type') == 'session_meta'
    except ValueError:
        return False


def pending_changes(path: str, after: int = -1) -> tuple[list[str], int]:
    pending: list[str] = []
    n = -1
    for n, (kind, what, cwd) in enumerate((codex_events if is_codex(path) else claude_events)(path)):
        if kind == 'cmd':
            if WT_CALL.search(HEREDOC.sub(' ', what)):
                pending = []
            elif n > after and command_change(what, cwd):
                pending.append(short_cmd(what))
        elif n <= after:
            continue
        elif kind == 'file':
            if what and not scratch(what, cwd):
                pending.append('edited ' + what.replace(HOME, '~'))
        else:
            pending.append('used ' + what)
    return pending, n


def acked(session: str) -> int:
    try:
        return int((STOP_STATE / session).read_text().strip())
    except (OSError, ValueError):
        return -1


def save_ack(session: str, n: int) -> None:
    try:
        STOP_STATE.mkdir(parents=True, exist_ok=True)
        (STOP_STATE / session).write_text(str(n))
        cutoff = time.time() - 30 * 86400
        for f in STOP_STATE.iterdir():
            if f.stat().st_mtime < cutoff:
                f.unlink()
    except OSError:
        pass


def cmd_stop(inp: dict) -> dict | None:
    if inp.get('stop_hook_active'):
        return None
    path = inp.get('transcript_path')
    if not path or not os.path.exists(path):
        return None
    session = re.sub(r'[^\w.-]', '_', str(inp.get('session_id') or Path(path).stem))
    changes, last = pending_changes(path, acked(session))
    if not changes:
        return None
    save_ack(session, last)
    seen: list[str] = []
    for c in reversed(changes):
        if c not in seen:
            seen.append(c)
    examples = '\n'.join('- ' + c for c in seen[:6])
    return {'decision': 'block', 'reason': (
        'Work Tracker check (wt hook): this session changed things after its last `wt` update, for example:\n'
        f'{examples}\n'
        'Follow the Work tracker rule now: find the task (the open-task list from session start, or '
        '`wt list -q "<words>"`), update it (`wt set <id> --progress N`, or `--status done` once verified; if '
        'verification comes later add `--note "verify: <what>, <when>"`), then `wt log "<what changed>" --project '
        '"<project>"`. Mid-task (you are asking the user something), a `--progress` update is enough. If these '
        'changes do not belong on the board (scratch, tests, memory only) or `wt` fails, say so in one line '
        'instead. This check asks once per change. Then end your reply.')}


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else ''
    try:
        inp = json.loads(sys.stdin.read() or '{}')
    except ValueError:
        inp = {}
    try:
        out = cmd_start(inp) if mode == 'start' else cmd_stop(inp) if mode == 'stop' else None
    except Exception as e:
        print(f'wt_hook {mode}: {e}', file=sys.stderr)
        return 0
    if out:
        print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
