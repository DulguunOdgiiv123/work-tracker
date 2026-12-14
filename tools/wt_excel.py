#!/usr/bin/env python3
from __future__ import annotations
import argparse
import csv
import os
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wt

def default_out() -> Path:
    if os.environ.get('WT_EXCEL_DIR'):
        return Path(os.environ['WT_EXCEL_DIR'])
    found = next(Path('/mnt/c/Users').glob('*/Documents/WorkTracker'), None)
    return (found or Path.home() / 'WorkTracker') / 'data'


OUT = default_out()
STATUS_MN = {'todo': 'Төлөвлөсөн', 'doing': 'Хийгдэж байгаа', 'done': 'Дууссан', 'postponed': 'Хойшилсон'}
REPORT_ORDER = {'done': 0, 'doing': 1, 'todo': 2, 'postponed': 3}
PRIO_MN = {'high': 'Өндөр', 'medium': 'Дунд', 'low': 'Бага'}
PRIO_RANK = {'high': 0, 'medium': 1, 'low': 2}
HEAD = ['Долоо хоног', '#', 'Ажлын нэр', 'Дэлгэрэнгүй мэдээлэл', 'Эхэлсэн', 'Дуусах', 'Төлөв', 'Явц %',
        'Чухал', 'Тэмдэглэл', 'Төсөл']


def add_days(d: str, n: int) -> str:
    return (date.fromisoformat(d) + timedelta(days=n)).isoformat()


def in_week(it: dict, wk: str) -> bool:
    end = add_days(wk, 6)
    return it.get('week') == wk or any(wk <= e['d'] <= end for e in it.get('log') or [])


def state_at(it: dict, wk: str) -> tuple[str, int]:
    end = add_days(wk, 6)
    past = [e for e in it.get('log') or [] if e['d'] <= end]
    if not past:
        return it['status'], it['progress']
    last = max(past, key=lambda e: e['d'])
    return last['s'], last['p']


def week_label(wk: str) -> str:
    return f"{wk.replace('-', '.')} — {add_days(wk, 4).replace('-', '.')} (W{date.fromisoformat(wk).isocalendar()[1]})"


def week_rows(items: list[dict], wk: str) -> list[list]:
    rows = []
    for it in items:
        if not in_week(it, wk):
            continue
        status, progress = state_at(it, wk)
        rows.append((it, status, progress))
    rows.sort(key=lambda r: (REPORT_ORDER[r[1]], PRIO_RANK.get(r[0].get('priority'), 1), r[0]['title']))
    label = week_label(wk)
    out = []
    for n, (it, status, progress) in enumerate(rows, 1):
        finish = (it.get('done_on') or it.get('due') or '') if status == 'done' else (it.get('due') or '')
        out.append([label, n, it['title'], it.get('detail') or '', it.get('start') or '', finish,
                    STATUS_MN[status], progress / 100, PRIO_MN.get(it.get('priority'), ''),
                    it.get('notes') or '', it.get('project') or ''])
    return out


def write_csv(path: Path, rows: list[list]) -> None:
    tmp = path.with_suffix('.tmp')
    with open(tmp, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(HEAD)
        w.writerows(rows)
    os.replace(tmp, path)


def build(state: dict, today: str) -> tuple[list[list], list[list]]:
    last_week = add_days(wt.monday(today), -7)
    weeks = {it['week'] for it in state['items'] if it.get('week')}
    weeks |= {wt.monday(e['d']) for it in state['items'] for e in it.get('log') or []}
    archive = []
    for wk in sorted((w for w in weeks if w < last_week), reverse=True):
        archive += week_rows(state['items'], wk)
    return week_rows(state['items'], last_week), archive


def main() -> int:
    p = argparse.ArgumentParser(description='Write last week and the archive as CSV files for the weekly Excel.')
    p.add_argument('--today', default=wt.today())
    p.add_argument('--out', default=str(OUT))
    a = p.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    try:
        last, archive = build(wt.load(), a.today)
    except wt.WtError as e:
        print(f'wt-excel: {e}', file=sys.stderr)
        return 1
    write_csv(out / 'last_week.csv', last)
    write_csv(out / 'archive.csv', archive)
    print(f'last week: {len(last)} rows, archive: {len(archive)} rows -> {out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
