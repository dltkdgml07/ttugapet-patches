"""Public game patch feed. Does not read Firebase or personal data."""
import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo
import requests
from bs4 import BeautifulSoup

ROOT = 'https://game.naver.com/lounge/ttukkapet'
GUIDE = 'https://ttugaguide.kr/index.php/guide?cat=%EC%97%85%EB%8D%B0%EC%9D%B4%ED%8A%B8&sort=new&view=table'
APPLE = 'https://itunes.apple.com/lookup?id=6741567125&country=kr'
KST = ZoneInfo('Asia/Seoul')
FILE = Path(__file__).with_name('patches.json')
PATCH = re.compile(r'업데이트|패치|테섭|테스트\s*서버|밸런스\s*조정|버전\s*안내')
GUIDE_PATCH = re.compile(r'업데이트\s*(?:예상|공지|정리|내역|내용|안내|사항|!|$)|테섭|테스트\s*서버|(?:밸런스|신규)\s*패치|버전\s*업데이트|\d+\s*(?:월|[-.])\s*\d+\s*(?:일)?\s*업데이트|버프너프')
TEST = re.compile(r'테섭|테스트\s*서버|업데이트\s*예상|다음\s*업데이트')
NOISE = re.compile(r'^(?:조회수?|댓글|공감|신고|공유|좋아요|북마크|이전글|다음글|목록|메뉴|로그인)\b')

def norm(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip()

def today():
    return dt.datetime.now(KST).date()

def date_of(text):
    m = re.search(r'\b(20\d{2})[.\-/년]\s*(\d{1,2})[.\-/월]\s*(\d{1,2})', text)
    if m:
        try: return dt.date(*map(int, m.groups())).isoformat()
        except ValueError: pass
    m = re.search(r'\[(\d{1,2})[-./](\d{1,2})\]|(\d{1,2})월\s*(\d{1,2})일', text)
    if m:
        mo, day = map(int, (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4)))
        try:
            date = dt.date(today().year, mo, day)
            if date > today() + dt.timedelta(days=30): date = date.replace(year=date.year-1)
            return date.isoformat()
        except ValueError: pass
    return ''

def item(id_, kind, title, url, date='', summary=''):
    title, summary = norm(title)[:240], str(summary or '').strip()[:1200]
    rev = hashlib.sha256(json.dumps([title,summary],ensure_ascii=False).encode()).hexdigest()[:24]
    return dict(id=id_, kind=kind, title=title, url=url, date=date, summary=summary, rev=rev)

def public_summary(text):
    # Small excerpts only, and link to the full original. Avoid user comments and counters.
    lines = [norm(x) for x in text.splitlines()]
    picks = []
    for line in lines:
        if re.match(r'^(?:[-•※◆■▶]|\d+[.)])\s*\S', line) and not NOISE.match(line):
            if line not in picks: picks.append(line)
        if len(picks)>=4: break
    if not picks: return ''
    return '주요 항목 일부 (전체 내용은 원문 참고)\n' + '\n'.join(picks)[:200]

def apple():
    r = requests.get(APPLE, timeout=25); r.raise_for_status()
    results = r.json().get('results', [])
    app = next((x for x in results if x.get('trackId')==6741567125), None)
    if not app or not app.get('version'): raise ValueError('앱 버전 정보 없음')
    ver = str(app['version']); date = str(app.get('currentVersionReleaseDate',''))[:10]
    notes = str(app.get('releaseNotes','')).strip()
    return [item('store:'+ver,'store','App Store '+ver+' 버전 업데이트','https://apps.apple.com/kr/app/id6741567125',date,notes[:1200])]

def links_from_html(html, base, kind):
    soup = BeautifulSoup(html,'html.parser'); found={}
    for a in soup.select('a[href]'):
        url=urljoin(base,a['href']); parsed=urlparse(url)
        text=norm(a.get_text(' ',strip=True))
        if kind=='official':
            m=re.fullmatch(r'/lounge/ttukkapet/board/detail/(\d+)/?',parsed.path)
            if parsed.hostname!='game.naver.com' or not m or not PATCH.search(text): continue
            if not re.search(r'업데이트\s*(?:공지|안내|내용|패치)|신규\s*버전|밸런스\s*패치|패치\s*(?:노트|안내|공지)|버전\s*업데이트',text): continue
        else:
            m=re.fullmatch(r'/(?:index\.php/)?guide/(\d+)/?',parsed.path)
            if parsed.hostname not in ('ttugaguide.kr','www.ttugaguide.kr') or not m or not GUIDE_PATCH.search(text): continue
        if not text or len(text)>500: continue
        clean=urljoin('https://'+('game.naver.com' if kind=='official' else 'ttugaguide.kr'),parsed.path)
        # Prefer compact actual title nodes; strip dynamic counters from fallback labels.
        text=re.split(r'\s+(?:조회수?|댓글|공감)\s*\d',text,1)[0]
        if m[1] not in found or len(text)<len(found[m[1]][1]): found[m[1]]=(clean,text)
    return found

def guide():
    r=requests.get(GUIDE,timeout=25);r.raise_for_status();found=links_from_html(r.text,GUIDE,'guide')
    if not found: raise ValueError('업데이트 글 링크 없음')
    out=[]
    for id_,(url,fallback) in list(found.items())[:12]:
        try:
            r=requests.get(url,timeout=20);r.raise_for_status();soup=BeautifulSoup(r.text,'html.parser');h=soup.find('h1');title=norm(h.get_text(' ',strip=True)) if h else fallback
            if not GUIDE_PATCH.search(title): title=fallback
            if not GUIDE_PATCH.search(title): continue
            # Prefer article-specific publication time, otherwise date in title.
            date=date_of(title)
            t=soup.find('time',datetime=True)
            if t: date=date_of(t['datetime']) or date
            article=soup.find('article'); summary=public_summary(article.get_text('\n',strip=True)) if article else ''
            out.append(item('guide:'+id_,'test' if TEST.search(title) else 'community',title,url,date,summary))
        except Exception as e: print('guide detail',id_,str(e)[:160])
    if not out: raise ValueError('업데이트 본문 읽기 실패')
    return out

def official():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True,args=['--no-sandbox'])
        page=browser.new_page(locale='ko-KR')
        page.goto(ROOT,wait_until='domcontentloaded',timeout=40000)
        try: page.locator('a[href*="/board/detail/"]').first.wait_for(timeout=16000)
        except Exception: pass
        found=links_from_html(page.content(),ROOT,'official')
        # Discover the update category from the visible navigation (no guessed endpoint).
        cats=page.locator('a[href]').evaluate_all("els=>els.filter(a=>/^(?:📝\\s*)?업데이트$/.test(a.innerText.trim())).map(a=>a.href)")
        for url in cats[:2]:
            if not url.startswith(ROOT+'/') or '/detail/' in url: continue
            try:
                page.goto(url,wait_until='domcontentloaded',timeout=35000);page.wait_for_timeout(2000)
                found.update(links_from_html(page.content(),ROOT,'official'))
            except Exception as e: print('official category',str(e)[:160])
        if not found: raise ValueError('공식 라운지 업데이트 링크 없음 (동적 페이지 또는 접근 제한)')
        out=[]
        for id_,(url,fallback) in sorted(found.items(),key=lambda x:int(x[0]),reverse=True)[:12]:
            try:
                page.goto(url,wait_until='domcontentloaded',timeout=35000);page.wait_for_timeout(1600)
                soup=BeautifulSoup(page.content(),'html.parser')
                body=page.locator('body').inner_text(timeout=10000)
                if not PATCH.search(body) or len(body)<100: raise ValueError('본문 로딩 실패')
                title=fallback
                for h in soup.select('h1,h2,h3,[class*="title" i]'):
                    v=norm(h.get_text(' ',strip=True))
                    if 8<len(v)<160 and PATCH.search(v) and (re.search(r'신규\s*버전|업데이트\s*(?:공지|안내)|패치\s*(?:공지|안내)',v)):
                        title=v;break
                article=soup.find('article'); text=article.get_text('\n',strip=True) if article else body
                # Excerpts only. A digest of actual article text permits edit detection without storing full text.
                summary=public_summary(text)
                if not summary: print('official article has no recognized excerpt',id_)
                out.append(item('naver:'+id_,'official',title,url,date_of(title),summary))
            except Exception as e: print('official detail',id_,str(e)[:160])
        browser.close()
        if not out: raise ValueError('공식 공지 본문 읽기 실패')
        return out

def merge(old, results):
    byid={x['id']:x for x in old if isinstance(x,dict) and 'id' in x}
    for x in results:
        prev=byid.get(x['id'])
        # Don't erase earlier excerpt if a transient rendering failure leaves the new one empty.
        if prev and prev.get('summary') and not x.get('summary'):
            x=item(x['id'],x['kind'],x['title'],x['url'],x['date'] or prev.get('date',''),prev['summary'])
        if prev and not x['date']: x['date']=prev.get('date','')
        x['firstSeen']=prev.get('firstSeen',dt.datetime.now(dt.timezone.utc).isoformat()) if prev else dt.datetime.now(dt.timezone.utc).isoformat()
        byid[x['id']]=x
    return sorted(byid.values(),key=lambda x:(x.get('date') or x.get('firstSeen','')[:10],x.get('firstSeen',''),x['id']),reverse=True)[:100]

def main():
    old=json.loads(FILE.read_text(encoding='utf-8')) if FILE.exists() else {'items':[]}
    results=[];sources={}
    # Independent failures never clear prior articles or masquerade as successful updates.
    for name,fn in [('official',official),('guide',guide),('store',apple)]:
        try:
            rows=fn();results.extend(rows);sources[name]='ok';print(name,len(rows))
        except Exception as e: sources[name]='error';print(name,'ERROR',str(e)[:300])
    feed={'schema':1,'checkedAt':dt.datetime.now(dt.timezone.utc).isoformat(),'sources':sources,'items':merge(old.get('items',[]),results)}
    FILE.write_text(json.dumps(feed,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')

if __name__=='__main__': main()
