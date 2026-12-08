"""Read public TTUGA GUIDE tier tables. No authentication or personal data."""
import datetime as dt, hashlib, json, re, time
from pathlib import Path
from urllib.parse import urljoin, urlparse
import requests
from bs4 import BeautifulSoup, Tag

BASE='https://ttugaguide.kr/index.php/tier'
SETS={'total':'총 랭킹','newbie':'뉴비','dojo':'도장','gold':'골드러쉬','jjom':'쫌비웨이브','x2cadbf':'쫌웨 칩','look':'외모'}
OUTPUT=Path('tiers.json')
COUNT=re.compile(r'(\d+)\s*마리\s*$')
DEX=re.compile(r'/(?:dex|tata)/\d+(?:/)?$')
STAGE=re.compile(r'^T\s*([1-4])\s*',re.I)
RANK=re.compile(r'^(서폿\s+(?:S\+|[SABCDE]|비추)|S\+|[SABCDE](?=\s|$)|NEWBIE|영양실조|연구필요|미안 얘들아|비추|번외|특수|지뢰|물|불|풀|바위|전기|서브 타타)(?=\s|$)')

def text(e): return ' '.join(e.get_text(' ',strip=True).split())
def url(value):
    u=urljoin(BASE,str(value or ''));p=urlparse(u)
    return u if p.scheme=='https' and p.hostname=='ttugaguide.kr' else ''
def pic(e):
    i=e.find('img')
    if i:
        for attr in ('data-src','data-original','src'):
            v=i.get(attr)
            if v and not v.startswith('data:') and url(v): return url(v)
    return ''
def candidates(root, chips):
    if not chips:
        for a in root.find_all('a',href=True):
            u=url(a['href'])
            if not u or not DEX.search(urlparse(u).path): continue
            n=text(a); m=STAGE.match(n);stage=int(m[1]) if m else None
            n=n[m.end():].strip() if m else n
            if not n or len(n)>70: continue
            yield a,{'name':n,'stage':stage,'url':u,'image':pic(a)}
    else:
        used=set()
        for i in root.find_all('img'):
            for p in i.parents:
                if p is root: break
                if not isinstance(p,Tag) or len(p.find_all('img'))!=1: break
                n=text(p)
                if n and len(n)<=70 and not COUNT.search(n):
                    if id(p) not in used:
                        used.add(id(p)); yield p,{'name':n,'stage':None,'url':'','image':pic(p)}
                    break

def parse(html,key):
    soup=BeautifulSoup(html,'html.parser')
    for tag in soup(['script','style','template','noscript']):tag.decompose()
    # Locate actual row headings by the displayed item count. Accept a row only
    # when its adjacent card count agrees, rather than guessing grades or names.
    groups=[]; covered=set(); expected={}; chips=key=='x2cadbf'
    for node in soup.find_all(string=COUNT):
        if not isinstance(node.parent,Tag):continue
        n=int(COUNT.search(str(node).strip())[1]);
        if not 0<n<=400:continue
        heading=node.parent; heading_text=text(heading)
        for parent in heading.parents:
            if not isinstance(parent,Tag):break
            full=text(parent)
            if len(full)>180 or len(list(candidates(parent,chips))):break
            if COUNT.search(full):heading=parent;heading_text=full
        label=COUNT.sub('',heading_text).strip();m=RANK.match(label)
        if not label:continue
        grade=m[1] if m else label
        desc=label[len(grade):].strip()
        if m: expected[grade]=n
        for p in heading.parents:
            if not isinstance(p,Tag) or p.name in ('body','html','[document]'):break
            cards=list(candidates(p,chips));
            if len(cards)>n:break
            if len(cards)!=n:continue
            ids={id(a) for a,_ in cards}
            if ids & covered:break
            # Header must precede cards; nested unrelated sections rejected.
            if not any(x is heading for x in p.descendants):continue
            sequence=[x for x in p.descendants if isinstance(x,Tag)]
            positions={id(x):j for j,x in enumerate(sequence)}
            if any(positions.get(id(a),-1)<positions.get(id(heading),0) for a,_ in cards):continue
            items=[x for _,x in cards]
            if key not in ('newbie','x2cadbf') and any(x['stage'] is None for x in items):continue
            if len({(x['name'],x['stage']) for x in items})!=n:continue
            if any(g['grade']==grade for g in groups):raise ValueError('duplicate grade '+grade)
            groups.append({'grade':grade,'description':desc,'items':items});covered|=ids;break
    if len(groups)<2 or sum(len(g['items']) for g in groups)<10:
        counts=[str(x).strip()[:90] for x in soup.find_all(string=COUNT)][:30]
        links=[text(a)[:70] for a in soup.find_all('a',href=True) if DEX.search(urlparse(url(a['href'])).path)][:15]
        raise ValueError(f'row validation failed: groups={len(groups)}, count labels={counts}, dex links={links}')
    actual={g['grade']:len(g['items']) for g in groups}
    missing={k:v for k,v in expected.items() if actual.get(k)!=v}
    if missing: raise ValueError('Incomplete rows: '+str(missing))
    # All displayed tier navigation labels must be represented where available.
    for a in soup.select('a[href^="#"]'):
        label=text(a)
        if not label or not RANK.fullmatch(label):continue
        target=soup.find(id=a['href'][1:])
        if target is not None and COUNT.search(text(target)[:150]) and label not in {g['grade'] for g in groups}:raise ValueError('missing grade '+label)
    page=text(soup)
    patch=re.search(r'\b(\d{1,2}\.\d{1,2})\s*패치',page)
    modified=re.search(r'\b(\d{1,2}\.\d{1,2})\s*수정',page)
    author=''
    # The displayed editor identity is adjacent to the revision date.
    if modified:
        for x in soup.find_all(string=re.compile(r'\d{1,2}\.\d{1,2}\s*수정')):
            for p in x.parents:
                if not isinstance(p,Tag):break
                t=text(p)
                if len(t)>180:break
                ma=re.search(r'\b(Ebebe|김진수|장첸|뽀라)\b',t)
                if ma:author=ma[1];break
            if author:break
    out={'key':key,'label':SETS[key],'url':BASE+'?set='+key,'patch':patch[1] if patch else '', 'modified':modified[1] if modified else '', 'editor':author,'groups':groups}
    # Revision is based on actual row membership/order, not timestamps or images.
    rank_data=[(g['grade'],[(i['name'],i['stage']) for i in g['items']]) for g in groups]
    out['rev']=hashlib.sha256(json.dumps(rank_data,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()[:24]
    return out

def main():
    try: old=json.loads(OUTPUT.read_text(encoding='utf-8'))
    except (OSError,ValueError): old={}
    previous={b['key']:b for b in old.get('boards',[]) if isinstance(b,dict) and 'key' in b}
    boards=[]; status={}; session=requests.Session()
    session.headers.update({'User-Agent':'TTUGAPET personal tier reader (public pages; hourly)','Accept':'text/html'})
    for key,label in SETS.items():
        try:
            r=session.get(BASE,params={'set':key},timeout=25);r.raise_for_status()
            b=parse(r.text,key); prior=previous.get(key)
            if prior and prior.get('rev')!=b['rev']:
                b['previous']={'rev':prior['rev'],'groups':prior['groups']}
            elif prior and 'previous' in prior:b['previous']=prior['previous']
            boards.append(b);status[key]='ok';print(f'{key}: {len(b["groups"])} groups, {sum(len(g["items"]) for g in b["groups"])} entries',flush=True)
        except Exception as e:
            status[key]='error';print(f'{key} ERROR {type(e).__name__}: {e}',flush=True)
            if key in previous:boards.append(previous[key])
        time.sleep(1)
    if not any(v=='ok' for v in status.values()):raise SystemExit('All tier tables failed; previous file preserved.')
    OUTPUT.write_text(json.dumps({'schema':1,'checkedAt':dt.datetime.now(dt.timezone.utc).isoformat(),'sources':status,'boards':boards},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
if __name__=='__main__':main()
