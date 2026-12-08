"""Collect only the public update board of the official Ttukkapet lounge."""
import datetime as dt
import hashlib
import html
import json
import re
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

ROOT = 'https://game.naver.com/lounge/ttukkapet'
BOARD = ROOT + '/board/2'
API = 'https://comm-api.game.naver.com/nng_main/v1/community/lounge/ttukkapet/feed'
FILE = Path(__file__).with_name('patches.json')
KST = ZoneInfo('Asia/Seoul')


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def request_content(session, url, params=None):
    r = session.get(url, params=params, timeout=25)
    print('HTTP', r.status_code, r.url, flush=True)
    r.raise_for_status()
    try:
        data = r.json()
    except ValueError as exc:
        raise ValueError('API returned non-JSON content: ' + str(r.headers.get('Content-Type'))) from exc
    if not isinstance(data, dict) or not isinstance(data.get('content'), dict):
        raise ValueError('Unexpected response structure; top-level keys: ' + str(list(data) if isinstance(data, dict) else type(data)))
    return data['content']


def created_at(value):
    s = str(value or '')
    if not re.fullmatch(r'\d{14}', s):
        raise ValueError('Unexpected createdDate format: ' + s[:40])
    return dt.datetime.strptime(s, '%Y%m%d%H%M%S').replace(tzinfo=KST).isoformat()


def check_board(row, feed):
    for obj in (row, feed):
        board = obj.get('board')
        board_id = board.get('boardId') if isinstance(board, dict) else obj.get('boardId')
        if board_id is not None and str(board_id) != '2':
            return False
    return True


def body_text(contents):
    if not isinstance(contents, str) or not contents.strip():
        raise ValueError('Article contents missing or unexpected type')
    # Lounge posts may use either HTML or a serialized editor document.
    try:
        obj = json.loads(contents)
    except ValueError:
        obj = None
    if isinstance(obj, (dict, list)):
        lines = []
        def walk(x):
            if isinstance(x, list):
                for v in x: walk(v)
            elif isinstance(x, dict):
                if isinstance(x.get('value'), str) and x.get('@ctype', x.get('type')) in ('textNode', 'text'):
                    lines.append(x['value'])
                else:
                    for v in x.values():
                        if isinstance(v, (dict, list)): walk(v)
        walk(obj)
        return '\n'.join(lines)
    soup = BeautifulSoup(contents, 'html.parser')
    for node in soup(['script', 'style']): node.decompose()
    # Preserve paragraph boundaries without splitting inline bold/linked text.
    for node in soup.find_all('br'):
        node.replace_with('\n')
    for node in soup.find_all(['p', 'div', 'li', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'tr', 'section', 'article']):
        node.append('\n')
    for node in soup.find_all(['td', 'th']):
        node.append('  ')
    return '\n'.join(line.strip() for line in soup.get_text().splitlines()).strip()


def patch_summary(text):
    """Show short identifiable patch headings, not the greeting or maintenance boilerplate."""
    clean = re.sub(r'[\u200b\u200c\u200d\ufeff]', '', text)
    # Only extract clearly numbered or bracketed content headings. Never infer facts.
    heading = re.compile(r'^\s*(?:\d{1,2}\s*[.)、．]|[①②③④⑤⑥⑦⑧⑨⑩]|[■◆▶]|\[)\s*(.+)$')
    topic = re.compile(r'신규|추가|개방|변경|조정|개선|밸런스|수정|최적화|콘텐츠|이벤트|진화|타타|쫌비|좀비|골드러시|온천|카드|보상|청사진|토네이도')
    boiler = re.compile(r'점검|업데이트\s*(?:시간|일시|보상|기간)|접속\s*불가|트레이너님|지급\s*됩니다')
    picked = []
    budget = 22
    for line in clean.splitlines():
        line = ' '.join(line.split())
        m = heading.match(line)
        if not m: continue
        title = m.group(1).strip(' []')
        if not title or len(title) > 75 or not topic.search(title) or boiler.search(title): continue
        if title in picked: continue
        words = len(title.split())
        if words > budget: continue
        picked.append(title)
        budget -= words
        if len(picked) >= 5: break
    if not picked:
        return '패치 세부 내용은 공식 공지 원문에서 확인할 수 있습니다.'
    return '주요 항목 일부 · 전체 내용은 원문 참고\n' + '\n'.join('• ' + x for x in picked)


def collect(session):
    data = request_content(session, API, {'boardId': 2, 'buffFilteringYN': 'N', 'limit': 25, 'offset': 0, 'order': 'NEW'})
    rows = data.get('feeds')
    if not isinstance(rows, list) or not rows:
        raise ValueError('No feeds returned for update board 2; refusing to publish an empty feed')
    candidates = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('feed'), dict):
            raise ValueError('Unexpected list entry structure')
        feed = row['feed']
        if not check_board(row, feed): continue
        fid = str(feed.get('feedId', ''))
        if not fid.isdigit(): raise ValueError('Invalid feedId')
        stamp = created_at(feed.get('createdDate'))
        candidates[fid] = (stamp, feed)
    if not candidates: raise ValueError('No valid posts in update board 2')
    out = []
    # Sort by actual creation time, not sticky-post position or first collection time.
    for fid, (stamp, feed) in sorted(candidates.items(), key=lambda v: (v[1][0], int(v[0])), reverse=True)[:12]:
        time.sleep(0.5)
        content = request_content(session, API + '/' + fid)
        detail = content.get('feed')
        if not isinstance(detail, dict) or str(detail.get('feedId', fid)) != fid or not check_board(content, detail):
            raise ValueError('Unexpected detail structure for ' + fid)
        title = ' '.join(html.unescape(str(detail.get('title') or feed.get('title') or '')).split())
        if not title: raise ValueError('Title missing: ' + fid)
        raw = detail.get('contents')
        text = body_text(raw)
        if not text.strip():
            raise ValueError('Article text missing after extraction: ' + fid)
        summary = patch_summary(text)
        rev = hashlib.sha256(json.dumps([title, raw], ensure_ascii=False).encode()).hexdigest()[:24]
        out.append(dict(id='naver:' + fid, kind='official', title=title[:240], url=ROOT + '/board/detail/' + fid,
                        date=stamp[:10], publishedAt=stamp, summary=summary, body=text, rev=rev))
        print('official', fid, stamp, title[:100], flush=True)
    return out


def merge(old, new):
    byid = {x['id']: x for x in old if isinstance(x, dict) and x.get('kind') == 'official' and re.fullmatch(r'naver:\d+', str(x.get('id', ''))) and x.get('publishedAt')}
    for x in new:
        x['firstSeen'] = byid.get(x['id'], {}).get('firstSeen') or now()
        byid[x['id']] = x
    return sorted(byid.values(), key=lambda x: (x['publishedAt'], int(x['id'].split(':')[1])), reverse=True)[:100]


def main():
    old = json.loads(FILE.read_text(encoding='utf-8')) if FILE.exists() else {'items': []}
    with requests.Session() as session:
        session.headers.update({'Accept': 'application/json', 'Referer': BOARD})
        new = collect(session)
    # Any request/validation failure raises before the old feed can be overwritten.
    result = dict(schema=1, checkedAt=now(), sources={'official': 'ok'}, items=merge(old.get('items', []), new))
    tmp = FILE.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(FILE)
    print('official OK:', len(new), 'posts; total:', len(result['items']), flush=True)


if __name__ == '__main__':
    main()
