"""Collect the official lounge and public TTUGA GUIDE update articles."""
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
NAVER_BOARDS = {2: '업데이트', 1: '공지사항', 18: '개발자 노트', 9: '타타 도감'}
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


def check_board(row, feed, board_id_expected=2):
    for obj in (row, feed):
        board = obj.get('board')
        board_id = board.get('boardId') if isinstance(board, dict) else obj.get('boardId')
        if board_id is not None and str(board_id) != str(board_id_expected):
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


# A portable document tree, not executable HTML. Keep only article content.
RICH_TAGS = set('p div span strong b em i u s strike del ins mark small sub sup h1 h2 h3 h4 h5 h6 blockquote ul ol li table thead tbody tfoot tr th td caption figure figcaption hr br img a video pre code'.split())
DROP_TAGS = set('script style noscript template form input button select textarea object embed svg math canvas link meta'.split())
RICH_STYLES = set('color background-color font-weight font-style font-size font-family text-decoration text-decoration-line text-align vertical-align line-height white-space'.split())


def safe_url(value, media=False, *, base_url=ROOT + "/", media_domains=("pstatic.net", "naver.com", "naver.net", "naver.jp", "navercloud.com")):
    from urllib.parse import urljoin, urlsplit
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        return ''
    try:
        u = urlsplit(urljoin(base_url, value.strip()))
        host = (u.hostname or '').lower()
        if u.scheme != 'https' or not host or u.username or u.password or u.port not in (None, 443):
            return ''
        if media and not any(host == d or host.endswith('.' + d) for d in media_domains):
            return ''
        return u.geturl()
    except ValueError:
        return ''


def style_attrs(value):
    out = {}
    for part in str(value or '').split(';'):
        k, sep, v = part.partition(':')
        k, v = k.strip().lower(), v.strip()
        if sep and k in RICH_STYLES and len(v) <= 120 and re.fullmatch(r"[\w\s#.,%()'\"+\-]+", v) and not re.search(r'url\s*\(|expression\s*\(|var\s*\(|(?:^|\s)(?:inherit|initial|revert|unset)(?:$|\s)', v, re.I):
            out[k] = v
    return out


def rich_document(contents, *, base_url=None, media_domains=None):
    from bs4 import NavigableString, Tag, Comment
    def doc_url(value, media=False):
        options = {}
        if base_url is not None: options["base_url"] = base_url
        if media_domains is not None: options["media_domains"] = media_domains
        return safe_url(value, media, **options)
    def node(tag, attrs=None, children=None):
        return [tag, attrs or {}, children or []]
    def link(url, title='영상 / 첨부 콘텐츠 보기'):
        return [node('a', {'href': url}, [title])] if url else []
    def media_url(values):
        for v in values:
            u = doc_url(v, True)
            if u:
                return u
        return ''
    def img(src, alt='', style=None):
        return node('img', {'src': src, 'alt': str(alt or '')[:240], 'style': style or {}})
    def walk_html(x):
        if isinstance(x, Comment): return []
        if isinstance(x, NavigableString): return [str(x).replace('\u200b', '').replace('\ufeff', '')]
        if not isinstance(x, Tag): return []
        name = x.name.lower()
        if name in DROP_TAGS: return []
        attrs = {}
        css = style_attrs(x.get('style'))
        if x.get('align') in ('left','center','right','justify'): css['text-align'] = x['align']
        if name == 'font':
            if x.get('color'): css.update(style_attrs('color:' + str(x['color'])))
            if x.get('face'): css.update(style_attrs('font-family:' + str(x['face'])))
            name = 'span'
        if css: attrs['style'] = css
        if name == 'img':
            src = media_url([x.get(k) for k in ('data-original','data-src','data-lazy-src','data-image-src','data-original-src','src')])
            if not src:
                src = media_url([s.strip().split()[0] for s in str(x.get('srcset','')).split(',') if s.strip()])
            return [img(src, x.get('alt',''), css)] if src else [node('span', {}, ['[원문 이미지 · 직접 표시할 수 없는 주소]'])]
        if name in ('video','iframe'):
            urls = [x.get('src'), x.get('data-src')] + [z.get('src') for z in x.find_all('source')]
            if name == 'video':
                src = media_url(urls)
                if src and re.search(r'\.(?:mp4|webm|ogg)(?:[?#]|$)', src, re.I):
                    return [node('video', {'src': src})]
            return next((link(u) for v in urls if (u := doc_url(v))), [])
        if name == 'source': return []
        kids = [v for c in x.children for v in walk_html(c)]
        if name == 'a':
            href = doc_url(x.get('href'))
            if href: attrs['href'] = href
            else: name = 'span'
        if name in ('td','th'):
            for k in ('colspan','rowspan'):
                v = str(x.get(k,''))
                if v.isdigit() and 1 <= int(v) <= 50: attrs[k] = int(v)
        if name not in RICH_TAGS:
            return [node('span', attrs, kids)] if css else kids
        if name in ('p','div','span','figure','figcaption') and not any(not isinstance(c,str) or c.strip() for c in kids): return []
        return [node(name, attrs, kids)]
    def editor_style(x):
        s = x.get('style')
        if not isinstance(s, dict): return style_attrs(s)
        aliases = {'fontColor':'color','color':'color','backgroundColor':'background-color','fontSize':'font-size','fontFamily':'font-family','textAlign':'text-align','align':'text-align','lineHeight':'line-height','fontWeight':'font-weight','fontStyle':'font-style','textDecoration':'text-decoration'}
        out = {}
        for k, css in aliases.items():
            v = s.get(k)
            if isinstance(v, (str,int,float)) and not isinstance(v,bool): out.update(style_attrs(css+':'+str(v)))
        if s.get('bold') is True: out['font-weight'] = 'bold'
        if s.get('italic') is True: out['font-style'] = 'italic'
        dec = []
        if s.get('underline') is True: dec.append('underline')
        if s.get('strikeThrough') is True: dec.append('line-through')
        if dec: out['text-decoration'] = ' '.join(dec)
        return out
    def walk_editor(x):
        if isinstance(x,list): return [v for c in x for v in walk_editor(c)]
        if not isinstance(x,dict): return []
        typ = str(x.get('@ctype') or x.get('type') or '').lower()
        css = editor_style(x)
        attrs = {'style':css} if css else {}
        if typ in ('textnode','text') and isinstance(x.get('value'),str):
            return [node('span', attrs, [x['value']])] if css else [x['value']]
        if typ in ('image','imagecomponent','photo'):
            src = media_url([x.get(k) for k in ('src','url','imageUrl','originalUrl','originalSrc')])
            if src: return [img(src,x.get('alt',''),css)]
        if typ in ('video','oembed','iframe','oglink'):
            for k in ('src','url','videoUrl','link'):
                u = doc_url(x.get(k))
                if u: return link(u)
        kids = [v for k,c in x.items() if k not in ('style','layout','meta','metadata','link','thumbnail') and isinstance(c,(dict,list)) for v in walk_editor(c)]
        tag = {'paragraph':'p','table':'table','tablerow':'tr','tablecell':'td','text':'div','imagegroup':'figure','quotation':'blockquote','list':'ul','listitem':'li'}.get(typ)
        return [node(tag,attrs,kids)] if tag and kids else kids
    try: obj = json.loads(contents)
    except (ValueError,TypeError): obj = None
    if isinstance(obj,(dict,list)):
        return walk_editor(obj)
    soup = BeautifulSoup(contents, 'html.parser')
    return [v for c in soup.children for v in walk_html(c)]


def rich_stats(tree):
    counts = {'images':0, 'tables':0, 'videos':0}
    def walk(nodes):
        for n in nodes:
            if not isinstance(n,list): continue
            if n[0] in ('img','table','video'): counts[{'img':'images','table':'tables','video':'videos'}[n[0]]] += 1
            walk(n[2])
    walk(tree)
    return counts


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


def collect_board(session, board_id):
    if board_id not in NAVER_BOARDS: raise ValueError('Unsupported Naver board')
    session.headers['Referer'] = ROOT + '/board/' + str(board_id)
    data = request_content(session, API, {'boardId': board_id, 'buffFilteringYN': 'N', 'limit': 25, 'offset': 0, 'order': 'NEW'})
    rows = data.get('feeds')
    if not isinstance(rows, list) or not rows:
        raise ValueError(f'No feeds returned for Naver board {board_id}; refusing to publish an empty feed')
    candidates = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('feed'), dict):
            raise ValueError('Unexpected list entry structure')
        feed = row['feed']
        if not check_board(row, feed, board_id): continue
        fid = str(feed.get('feedId', ''))
        if not fid.isdigit(): raise ValueError('Invalid feedId')
        stamp = created_at(feed.get('createdDate'))
        candidates[fid] = (stamp, feed)
    if not candidates: raise ValueError(f'No valid posts in Naver board {board_id}')
    out = []
    # Sort by actual creation time, not sticky-post position or first collection time.
    for fid, (stamp, feed) in sorted(candidates.items(), key=lambda v: (v[1][0], int(v[0])), reverse=True)[:12]:
        time.sleep(0.5)
        content = request_content(session, API + '/' + fid)
        detail = content.get('feed')
        if not isinstance(detail, dict) or str(detail.get('feedId', fid)) != fid or not check_board(content, detail, board_id):
            raise ValueError('Unexpected detail structure for ' + fid)
        title = ' '.join(html.unescape(str(detail.get('title') or feed.get('title') or '')).split())
        if not title: raise ValueError('Title missing: ' + fid)
        raw = detail.get('contents')
        text = body_text(raw)
        summary = patch_summary(text)
        rich = rich_document(raw)
        stats = rich_stats(rich)
        if not text.strip() and not stats['images'] and not stats['videos']:
            raise ValueError('Article body missing after extraction: ' + fid)
        print("rich", fid, stats, flush=True)
        rev = hashlib.sha256(json.dumps([title, raw], ensure_ascii=False).encode()).hexdigest()[:24]
        out.append(dict(id='naver:' + fid, kind='official', boardId=board_id, title=title[:240], url=ROOT + '/board/detail/' + fid,
                        date=stamp[:10], publishedAt=stamp, summary=summary, body=text, rich=rich, richStats=stats, rev=rev))
        print('official', board_id, fid, stamp, title[:100], flush=True)
    return out


def collect(session):
    out = {}
    for board_id in NAVER_BOARDS:
        items = collect_board(session, board_id)
        for item in items:
            if item['id'] in out and out[item['id']]['boardId'] != board_id:
                raise ValueError('Ambiguous Naver board for ' + item['id'])
            out[item['id']] = item
    return list(out.values())


GUIDE_ROOT = 'https://ttugaguide.kr'
GUIDE_BOARD = GUIDE_ROOT + '/index.php/guide'
GUIDE_AGENT = 'TTUGAPET-Patch-Collector/1.0 (public update index)'


def guide_rules(robots):
    # Conservative: respect every Disallow directive, including wildcards.
    denied = []
    for line in robots.splitlines():
        key, sep, value = line.split('#', 1)[0].partition(':')
        if sep and key.strip().lower() == 'disallow' and value.strip():
            value = value.strip()
            end = value.endswith('$')
            if end: value = value[:-1]
            denied.append(re.compile('^' + re.escape(value).replace(r'\*', '.*') + ('$' if end else '')))
    return denied


def guide_allowed(url, rules):
    from urllib.parse import urlsplit
    u = urlsplit(url)
    if u.scheme != 'https' or u.netloc != 'ttugaguide.kr' or u.fragment:
        return False
    return not any(rule.match(u.path + ('?' + u.query if u.query else '')) for rule in rules)


def guide_get(session, url, rules=None):
    if rules is not None and not guide_allowed(url, rules):
        raise ValueError('Guide robots.txt disallows ' + url)
    time.sleep(1)
    with session.get(url, timeout=25, stream=True, allow_redirects=False) as r:
        print('guide HTTP', r.status_code, url, flush=True)
        if r.status_code != 200: raise ValueError('Guide HTTP ' + str(r.status_code) + ': ' + url)
        expected = 'text/plain' if url.endswith('/robots.txt') else 'text/html'
        if expected not in r.headers.get('Content-Type', '').lower(): raise ValueError('Unexpected guide content type')
        data = bytearray()
        for chunk in r.iter_content(65536):
            data.extend(chunk)
            if len(data) > 8 * 1024 * 1024: raise ValueError('Guide response too large')
    return bytes(data).decode('utf-8-sig', errors='strict')


def discover_guide(fetch, rules):
    from urllib.parse import urljoin, urlsplit
    queue, visited, found, pinned = [GUIDE_BOARD], set(), set(), set()
    while queue:
        url = queue.pop(0)
        if url in visited: continue
        if len(visited) >= 30: raise ValueError('Guide pagination safety limit; incomplete discovery')
        if not guide_allowed(url, rules): raise ValueError('Guide pagination blocked')
        soup = BeautifulSoup(fetch(url), 'html.parser')
        visited.add(url)
        rows = 0
        for a in soup.find_all('a', href=True):
            u = urlsplit(urljoin(url, a['href']))
            if u.scheme != 'https' or u.netloc != 'ttugaguide.kr': continue
            if u.path == '/index.php/guide' and re.fullmatch(r'page=[1-9]\d*', u.query):
                page = GUIDE_BOARD if u.query == 'page=1' else GUIDE_BOARD+'?'+u.query
                if page not in visited and page not in queue:
                    if not guide_allowed(page, rules): raise ValueError('Guide pagination blocked')
                    queue.append(page)
            m = re.fullmatch(r'/index\.php/guide/(\d+)/?', u.path)
            if not m or u.query: continue
            rows += 1
            if any(x.get_text(' ', strip=True) == '업데이트' for x in a.select('.pill')): found.add(m[1])
            # Pinned cards show only "공지" rather than their actual category.
            if 'nt-row' in a.get('class', []): pinned.add(m[1])
        if not rows: raise ValueError('Guide list structure changed: ' + url)
    if not found: raise ValueError('No guide update articles discovered')
    print('guide pages:', len(visited), 'update ids:', len(found), 'pinned:', len(pinned), flush=True)
    return found, pinned


def parse_guide_article(raw, fid, required=True):
    soup = BeautifulSoup(raw, 'html.parser')
    crumb = soup.select_one('nav.pv-crumb')
    if not crumb: raise ValueError('Guide category missing: ' + fid)
    if not any(a.get_text(' ', strip=True) == '업데이트' for a in crumb.select('a')):
        if required: raise ValueError('Guide category mismatch: ' + fid)
        return None
    title = soup.select_one('h1.pv-title')
    meta = soup.select_one('header.pv-head .cv-meta')
    article = soup.select_one('article.pv-body > .body')
    if not title or not meta or not article: raise ValueError('Guide article structure changed: ' + fid)
    title = ' '.join(title.get_text(' ', strip=True).split())
    dates = [re.fullmatch(r'·\s*(\d{4}\.\d{2}\.\d{2})', x.get_text(' ', strip=True)) for x in meta.find_all('span', recursive=False)]
    dates = [m[1] for m in dates if m]
    if not title or len(dates) != 1: raise ValueError('Guide title/date missing or ambiguous: ' + fid)
    stamp = dt.datetime.strptime(dates[0], '%Y.%m.%d').replace(tzinfo=KST).isoformat()
    # Preserve the source article body in the same sanitized document format as Naver.
    # Only run full-content republication when the relevant permissions are in place.
    for x in article(['script','style']): x.decompose()
    if not article.get_text(' ', strip=True) and not article.find('img'): raise ValueError('Empty guide article: ' + fid)
    toc = soup.select_one('article.pv-body > nav.cv-toc')
    headings, budget = [], 18
    if toc:
        for a in toc.find_all('a'):
            line = ' '.join(a.get_text(' ', strip=True).split())
            words = len(line.split())
            if line and line not in headings and len(line) <= 75 and words <= budget:
                headings.append(line); budget -= words
            if len(headings) >= 3: break
    summary = '주요 항목 일부 · 전체 내용은 원문 참고\n'+'\n'.join('• '+x for x in headings) if headings else '자세한 내용은 뚜까이드 원문에서 확인할 수 있습니다.'
    # Revision includes the actual body and media references, not views/comments or author badges.
    rev = hashlib.sha256(json.dumps([title, str(article)], ensure_ascii=False).encode()).hexdigest()[:24]
    url = GUIDE_BOARD+'/'+fid
    raw_body = str(article)
    text = body_text(raw_body)
    rich = rich_document(raw_body, base_url=url, media_domains=('ttugaguide.kr',))
    stats = rich_stats(rich)
    if not rich or (not text and not stats['images'] and not stats['videos']):
        raise ValueError('Guide full body extraction failed: ' + fid)
    # The front-end caps rendered trees; reject oversized articles instead of silently truncating.
    def tree_size(nodes, depth=0):
        if depth > 60: raise ValueError('Guide body exceeds display depth: ' + fid)
        return sum(1 + (tree_size(n[2], depth+1) if isinstance(n, list) and n[2] else 0) for n in nodes)
    if tree_size(rich) > 40000: raise ValueError('Guide body exceeds display capacity: ' + fid)
    print('guide rich', fid, stats, flush=True)
    return dict(id='guide:'+fid, kind='guide', title=title[:240], url=url,
                date=stamp[:10], publishedAt=stamp, summary=summary, body=text, rich=rich, richStats=stats, rev=rev)


def collect_guide(session):
    robots = guide_get(session, GUIDE_ROOT+'/robots.txt')
    if not re.search(r'^User-agent\s*:', robots, re.M|re.I): raise ValueError('Invalid guide robots.txt')
    rules = guide_rules(robots)
    fetch = lambda url: guide_get(session, url, rules)
    found, pinned = discover_guide(fetch, rules)
    out = []
    for fid in sorted(found | pinned, key=int, reverse=True):
        item = parse_guide_article(fetch(GUIDE_BOARD+'/'+fid), fid, fid in found)
        if item: out.append(item)
    if not out: raise ValueError('No guide updates extracted')
    return out


def merge(old, new):
    prefixes = {'official':'naver', 'guide':'guide'}
    byid = {x['id']: x for x in old if isinstance(x, dict) and x.get('kind') in prefixes and re.fullmatch(prefixes[x['kind']]+r':\d+', str(x.get('id',''))) and x.get('publishedAt')}
    for x in new:
        x['firstSeen'] = byid.get(x['id'], {}).get('firstSeen') or now()
        byid[x['id']] = x
    ordered = sorted(byid.values(), key=lambda x: (x['publishedAt'], int(x['id'].split(':')[1]), x['kind']), reverse=True)
    board_ids = {str(board_id) for board_id in NAVER_BOARDS}
    counts = dict.fromkeys([*board_ids, 'guide'], 0)
    result = []
    # Keep the latest five posts per displayed category. Legacy official posts
    # without a recognized boardId belong to board 2, as in the existing UI.
    for x in ordered:
        category = 'guide' if x['kind'] == 'guide' else str(x.get('boardId', '2'))
        if x['kind'] == 'official' and category not in board_ids:
            category = '2'
        if counts[category] < 5:
            result.append(x); counts[category] += 1
    return result

def main():
    old = json.loads(FILE.read_text(encoding='utf-8')) if FILE.exists() else {'items': []}
    with requests.Session() as session:
        session.headers.update({'Accept': 'application/json', 'Referer': BOARD})
        new = collect(session)
    with requests.Session() as session:
        session.headers.update({'Accept': 'text/html, text/plain', 'User-Agent': GUIDE_AGENT})
        guide = collect_guide(session)
    # Any request/validation failure raises before the old feed can be overwritten.
    result = dict(schema=1, checkedAt=now(), sources={'official': 'ok', 'guide':'ok'}, items=merge(old.get('items', []), new + guide))
    tmp = FILE.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(FILE)
    print('official OK:', len(new), 'guide OK:', len(guide), 'posts; total:', len(result['items']), flush=True)


if __name__ == '__main__':
    main()
