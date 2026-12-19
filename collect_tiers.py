"""Read public TTUGA GUIDE tier tables. No authentication or personal data."""
import datetime as dt, hashlib, json, re, time, unicodedata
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

# Public strategy boards: count one article once per Tata family, regardless of evolution or slot.
STRAT='https://ttugaguide.kr/index.php/strat'
BOSSES=('어인 쫌비','결재 쫌비','가왕 쫌비','건달 쫌비','취객 쫌비')

def dex_id(value):
    m=re.search(r'/(?:dex|tata)/(\d+)/?$',urlparse(url(value)).path)
    return m[1] if m else None

def patch_cutoff(today):
    # Use only an explicit update-time line, never the notice publication date.
    try: items=json.loads(Path('patches.json').read_text(encoding='utf-8')).get('items',[])
    except (OSError,ValueError): items=[]
    dates=[]
    for i in items:
        if not re.search(r'신규\s*버전|버전\s*업데이트',str(i.get('title',''))):continue
        for m in re.finditer(r'업데이트\s*시간\s*[:：]\s*(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일',str(i.get('body',''))):
            try:
                d=dt.date(*map(int,m.groups()))
                if d<=today:dates.append(d)
            except ValueError:pass
    # Known 0.53 patch, if the existing official feed is unavailable.
    known=dt.date(2026,12,2)
    if known<=today:dates.append(known)
    return max(dates).isoformat() if dates else None

def article_urls(html,kind):
    soup=BeautifulSoup(html,'html.parser'); seen=set(); result=[]
    for a in soup.find_all('a',href=True):
        u=url(a['href'])
        if not u or not re.fullmatch(r'/index\.php/strat/'+kind+r'/\d+/?',urlparse(u).path):continue
        u=u.split('?')[0].split('#')[0].rstrip('/')
        if u not in seen:seen.add(u);result.append(u)
    return result

def parse_article(html,kind):
    soup=BeautifulSoup(html,'html.parser')
    for t in soup(['script','style','template','noscript']):t.decompose()
    if not soup.find('h1'):raise ValueError('missing article heading')
    whole=text(soup)
    dm=re.search(r'(\d{4})[.\-](\d{1,2})[.\-](\d{1,2})\s*·\s*조회',whole)
    if not dm:raise ValueError('missing article date')
    day=dt.date(*map(int,dm.groups())).isoformat()
    # The actual board is before the clone-board control; later previews,
    # related articles and skill links must not be counted.
    cards=[];builder=False
    for a in soup.find_all('a',href=True):
        t=text(a)
        if '이 배치로 내 배치 만들기' in t:
            builder=True;break
        ident=dex_id(a['href']);st=re.fullmatch(r'T\s*([1-4])',t)
        if ident and st:cards.append((ident,int(st[1])))
    if not builder:
        # The site has many screenshot-only posts. No board => no denominator.
        if cards:raise ValueError('board cells without clone control')
        return None
    if not cards or len(cards)>(15 if kind=='raid' else 25):raise ValueError('unverified board cell count: '+str(len(cards)))
    if kind=='raid':
        # Prefer explicit boss label in the article, not its attacking element.
        boss_links=[]
        for a in soup.find_all('a',href=True):
            t=text(a)
            for b in BOSSES:
                if re.fullmatch(r'보스\s*'+re.escape(b)+r'\s*(?:물|불|풀|땅|바위|전기)?',t):boss_links.append(b)
        if len(set(boss_links))!=1:raise ValueError('boss label not verified')
        group=boss_links[0]
    else:
        m=re.search(r'시나리오\s+(\d{1,3})\s*-\s*\d{1,3}',whole)
        if not m:raise ValueError('scenario stage not verified')
        n=int(m[1]);group=f'{((n-1)//10)*10+1}~{((n-1)//10+1)*10}단계'
    return {'date':day,'group':group,'units':sorted({i for i,s in cards})}

def summarize(records):
    out={'sample':0,'counts':{},'groups':{}}
    for r in records:
        out['sample']+=1
        g=out['groups'].setdefault(r['group'],{'sample':0,'counts':{}});g['sample']+=1
        # A family may occupy multiple slots and evolution stages in one article.
        for unit in {str(u).split('|',1)[0] for u in r['units']}:
            for d in (out,g):d['counts'][unit]=d['counts'].get(unit,0)+1
    return out

def collect_usage_mode(session,kind,cutoff):
    # Bounded daily scan: 3 newest scenario pages, up to 5 raid pages.
    # No images downloaded, no OCR, no login. Stop after an empty/repeated page.
    started=time.monotonic()
    ids=[];seen=set();pages=0;limit=60 if kind=='sc' else 100
    for p in range(1,4 if kind=='sc' else 6):
        params={'kind':kind,'page':p}
        if kind=='sc':params['sort']='new'
        r=session.get(STRAT,params=params,timeout=15);r.raise_for_status();time.sleep(1)
        links=article_urls(r.text,kind)
        if not links and p==1:raise ValueError('no strategy article links')
        fresh=[u for u in links if u not in seen];seen.update(fresh)
        if not fresh:break
        ids.extend(fresh);pages+=1
        if len(ids)>=limit:break
    records=[];excluded=0;errors=0;ids=ids[:limit]
    for u in ids:
        if time.monotonic()-started>180:raise TimeoutError('daily strategy scan time budget exceeded')
        try:
            r=session.get(u,timeout=12);r.raise_for_status();a=parse_article(r.text,kind)
            if a:records.append(a)
            else:excluded+=1
        except Exception as e:
            errors+=1;print(f'usage {kind} {u}: {type(e).__name__} {e}',flush=True)
            # Abort repeated failures instead of hammering a failing source.
            if errors>=5 and not records:raise ValueError('repeated article parse/request failures')
        finally:time.sleep(1)
    if errors and not records:raise ValueError('no verified board; article errors')
    current=[a for a in records if cutoff and a['date']>=cutoff]
    return {'countBy':'family','checkedAt':dt.datetime.now(dt.timezone.utc).isoformat(),'cutoff':cutoff,'examined':len(ids),'excluded':excluded,'errors':errors,'pages':pages,'limit':limit,'all':summarize(records),'current':summarize(current),'dateFrom':min((a['date'] for a in records),default=None),'dateTo':max((a['date'] for a in records),default=None)}

def update_usage(session,old):
    now=dt.datetime.now(dt.timezone.utc); prior=old.get('usage',{})
    # Old stage-level totals cannot be converted exactly: overlap per article is lost.
    # Force a fresh scan on upgrade; never reuse incompatible counts on failure.
    if not isinstance(prior,dict) or prior.get('schema')!=2 or prior.get('countBy')!='family':prior={}
    cutoff=patch_cutoff(now.astimezone(dt.timezone(dt.timedelta(hours=9))).date())
    try:
        last=dt.datetime.fromisoformat(prior.get('attemptedAt',''))
        if prior.get('cutoff')==cutoff and (now-last).total_seconds()<24*3600:return prior
    except (ValueError,TypeError):pass
    out={'schema':2,'countBy':'family','attemptedAt':now.isoformat(),'cutoff':cutoff,'modes':{},'status':{}}
    for kind in ('sc','raid'):
        try:
            m=collect_usage_mode(session,kind,cutoff);out['modes'][kind]=m;out['status'][kind]='partial' if m['errors'] else 'ok'
            print(f'usage {kind}: {m["all"]["sample"]}/{m["examined"]}, current {m["current"]["sample"]}',flush=True)
        except Exception as e:
            print(f'usage {kind} ERROR: {e}',flush=True);out['status'][kind]='error'
            previous=prior.get('modes',{}).get(kind)
            if isinstance(previous,dict) and previous.get('countBy')=='family':out['modes'][kind]=previous
    return out

# Append-only revision history. A collection timestamp is the observation time,
# not the exact time an editor changed the source page.
TIER_CHANGE_ORDER=('S+','S','A','B','C','D','E','비추')

def history_change_kind(before, after):
    if before=='미등재': return 'new'
    if after=='미등재': return 'removed'
    a,b=before.split(' / '),after.split(' / ')
    if len(a)!=1 or len(b)!=1: return 'changed'
    def split(value):
        m=re.fullmatch(r'(.*?)(?:\s+(\d+)위)?',value.strip())
        grade,rank=m.groups()
        return grade.startswith('서폿 '),grade.removeprefix('서폿 '),int(rank) if rank else None
    sa,g,r=split(a[0]);sb,h,t=split(b[0])
    if sa!=sb or g not in TIER_CHANGE_ORDER or h not in TIER_CHANGE_ORDER: return 'changed'
    delta=TIER_CHANGE_ORDER.index(g)-TIER_CHANGE_ORDER.index(h)
    if delta: return 'up' if delta>0 else 'down'
    if r is not None and t is not None and r!=t: return 'up' if r>t else 'down'
    return 'changed'

def history_rows(prior, current):
    def collect(groups):
        result={}
        for g in groups:
            for i in g['items']:
                k=(''.join(unicodedata.normalize('NFC',i['name']).split()), i.get('stage'))
                v=result.setdefault(k, {'item':{a:i.get(a) for a in ('name','stage','url','image')}, 'grades':{}})
                rank=i.get('rank')
                v['grades'][g['grade']]=rank if type(rank) is int and rank>0 else None
        return result
    def label(v):
        return ' / '.join(g+(f' {r}위' if r is not None else '') for g,r in v['grades'].items())
    old,cur=collect(prior['groups']),collect(current['groups'])
    rows=[]
    for k,v in cur.items():
        p=old.get(k)
        if p is None:
            rows.append({'item':v['item'],'from':'미등재','to':label(v),'kind':'new'}); continue
        a,z=p['grades'],v['grades']
        rank_changed=any(g in a and a[g] is not None and r is not None and a[g]!=r for g,r in z.items())
        if a.keys()==z.keys() and not rank_changed:continue
        before,after=label(p),label(v)
        rows.append({'item':v['item'],'from':before,'to':after,'kind':history_change_kind(before,after)})
    for k,v in old.items():
        if k not in cur:rows.append({'item':v['item'],'from':label(v),'to':'미등재','kind':'removed'})
    return rows

def history_entry(prior, current):
    return {'key':current['key'],'fromRev':prior['rev'],'toRev':current['rev'],
            'modified':current.get('modified',''),'patch':current.get('patch',''),
            'rows':history_rows(prior,current)}

def update_history(old, boards, status, detected_at):
    existing=old.get('history')
    if existing is None:
        # Recover the one previous comparison per board already in the feed.
        # Never label it as a newly observed revision or invent its timestamp.
        history=[]
        legacy=[history_entry(b['previous'],b) for b in old.get('boards',[]) if b.get('previous') and b['previous'].get('rev')!=b.get('rev')]
        if legacy:history.append({'detectedAt':None,'boards':legacy})
    else:
        if not isinstance(existing,list):raise ValueError('Invalid saved tier history; refusing to overwrite')
        history=[{**event,'boards':[{**board,'rows':[{**row,'kind':history_change_kind(row['from'],row['to'])} for row in board['rows']]} for board in event['boards']]} for event in existing]
    previous={b['key']:b for b in old.get('boards',[])}
    changed=[history_entry(previous[b['key']],b) for b in boards if status.get(b['key'])=='ok' and b['key'] in previous and previous[b['key']]['rev']!=b['rev']]
    if changed:history.append({'detectedAt':detected_at,'boards':changed})
    return history

def main():
    try: old=json.loads(OUTPUT.read_text(encoding='utf-8'))
    except FileNotFoundError: old={}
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
    history=update_history(old,boards,status,dt.datetime.now(dt.timezone.utc).isoformat())
    usage=update_usage(session,old)
    payload={'history':history,'schema':1,'checkedAt':dt.datetime.now(dt.timezone.utc).isoformat(),'sources':status,'boards':boards,'usage':usage}
    tmp=OUTPUT.with_suffix('.tmp');tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');tmp.replace(OUTPUT)
if __name__=='__main__':main()
