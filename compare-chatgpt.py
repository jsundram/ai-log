#!/usr/bin/env python3
"""Compare a browser capture against an official ZIP, by message ID and month.

Usage: python3 compare-chatgpt.py browser.json official.zip [YYYY-MM]
Prints counts and titles, never message contents. Does not modify either input.
"""
import collections
import datetime
import json
import sys
import zipfile
from zoneinfo import ZoneInfo


def compare(capture, archive, month=None):
    month = month or capture['month']
    year, mon = map(int, month.split('-'))
    tz = ZoneInfo(capture.get('timezone') or 'America/New_York')
    start = datetime.datetime(year, mon, 1, tzinfo=tz).timestamp()
    end = datetime.datetime(year + (mon == 12), mon % 12 + 1, 1, tzinfo=tz).timestamp()
    browser = {c['id']: c for c in capture['conversations']}
    official = {}
    with zipfile.ZipFile(archive) as z:
        for name in z.namelist():
            if name.startswith('conversations') and name.endswith('.json'):
                for c in json.loads(z.read(name)):
                    official[c.get('id') or c['conversation_id']] = c
    def in_month(m):
        t = m.get('create_time')
        return isinstance(t, (float, int)) and start <= t < end
    def role(m):
        return (m.get('author') or {}).get('role', 'unknown')
    totals, missing, extras = collections.Counter(), [], collections.Counter()
    for cid, c in official.items():
        messages = [n['message'] for n in (c.get('mapping') or {}).values()
                    if n.get('message') and in_month(n['message'])]
        if not messages:
            continue
        totals['official_chats'] += 1
        totals['official_messages'] += len(messages)
        record = browser.get(cid, {})
        bm = {m['id']: m for m in record.get('data', {}).get('messages', [])}
        # Retain the tree response separately and compare its contents too.
        for n in record.get('full_tree', {}).get('mapping', {}).values():
            if n.get('message'):
                bm.setdefault(n['message']['id'], n['message'])
        absent = [m for m in messages if m['id'] not in bm]
        changed = [m for m in messages if m['id'] in bm
                   and m.get('content') != bm[m['id']].get('content')]
        totals['missing_messages'] += len(absent)
        totals['changed_content'] += len(changed)
        if cid not in browser:
            totals['missing_chats'] += 1
        if absent or changed:
            missing.append({'title': c.get('title'), 'id': cid,
                            'missing_roles': dict(collections.Counter(role(m) for m in absent)),
                            'changed_content': len(changed)})
    for cid, c in browser.items():
        ids = {n['message']['id'] for n in official.get(cid, {}).get('mapping', {}).values()
               if n.get('message')}
        for m in c['data'].get('messages', []):
            if in_month(m) and m['id'] not in ids:
                extras[role(m)] += 1
    return {'month': month, 'timezone': str(tz), 'counts': dict(totals),
            'differences': missing, 'browser_only_roles': dict(extras)}


if __name__ == '__main__':
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    with open(sys.argv[1]) as f:
        capture = json.load(f)
    print(json.dumps(compare(capture, sys.argv[2], sys.argv[3] if len(sys.argv) == 4 else None),
                     ensure_ascii=False, indent=2))
