"""TTUGAPET development-only breadth evaluation; replaces old weighted scores.
No archive of derived evaluations. Original integration and evidence remain unchanged.
"""
import argparse
import hashlib
import json
import os
import re
import tempfile
from collections import Counter
from pathlib import Path
from build_content import build, require

CONTENTS = ('scenario', 'gold', 'jjom', 'raid', 'dojo')
ELEMENTS = {'물', '불', '풀', '바위', '전기'}
# Explicit provisional criterion, not an Ebebe threshold or strength measurement.
USAGE_THRESHOLD = 10
SENSITIVITY_THRESHOLDS = (5, 15)
POSITIVE = {'gold': {'S+', 'S', 'A'}, 'jjom': {'S+', 'S', 'A', '서폿 S+', '서폿 A'}}
CORE = {'gold': {'S+'}, 'jjom': {'S+', '서폿 S+'}}
ALTERNATIVE = {'gold': {'B'}, 'jjom': {'B'}}
CONDITIONAL = {'gold': {'A'}, 'jjom': {'A', '서폿 A'}}
NEGATIVE = {'gold': {'미안 얘들아'}, 'jjom': {'비추', '서폿 비추', '서폿 B', '번외'}}
TOTAL_GRADES = {'S+', 'S', 'A', 'B', 'C', 'D', 'E', '영양실조'}

def tier_for_count(n):
    return 'S' if n >= 4 else {3:'A', 2:'B', 1:'C', 0:'D'}[n]

def guide_reference(t, families):
    require(t['sources'].get('total') == 'ok', 'total guide source unhealthy')
    boards = [b for b in t['boards'] if b['key'] == 'total']
    require(len(boards) == 1, 'missing or duplicate total guide')
    known = {f['familyId']: f['names'] for f in families}
    result = {}
    for group in boards[0]['groups']:
        grade = group['grade']
        require(grade in TOTAL_GRADES, 'unrecognized total guide grade')
        for item in group['items']:
            m = re.search(r'/dex/(\d+)/?$', item['url'])
            require(m is not None, 'invalid total guide id')
            fid, stage = int(m[1]), item['stage']
            require(fid in known and type(stage) is int and 1 <= stage <= len(known[fid]) and known[fid][stage-1] == item['name'], 'total guide identity mismatch')
            # Multiple evolution entries would be retained as a conflict, never silently collapsed.
            result.setdefault(fid, set()).add(grade)
    require(bool(result), 'empty total guide')
    return {i: sorted(v) for i, v in result.items()}, {k:boards[0].get(k) for k in ('patch','modified','rev')}

def observed(lo, hi, denominator, threshold):
    require(type(denominator) is int and denominator > 0 and type(lo) is int and type(hi) is int and 0 <= lo <= hi <= denominator, 'invalid adoption counts')
    if lo * 100 >= denominator * threshold: status = 'observed'
    elif hi * 100 >= denominator * threshold: status = 'borderline'
    else: status = 'below_cutoff'
    return {'status':status, 'adoptionCounts':[lo,hi]}

def listed(key, entries):
    # Dojo names are T1 family identifiers, NOT proof of T1-only usefulness.
    grades = {e['grade'] for e in entries if key == 'dojo' or e['item']['stage'] >= 3}
    if not grades: return {'status':'unrated'}
    if key == 'dojo':
        if grades & ELEMENTS: status='recommended'
        elif grades == {'서브 타타'}: status='alternative'
        else: status='unrated'
    else:
        # Conflicting stages remain visible, rather than averaging or declaring a definite rating.
        if grades <= POSITIVE[key]: status = 'core' if grades <= CORE[key] else 'recommended'
        elif grades <= ALTERNATIVE[key]: status = 'alternative'
        elif grades <= NEGATIVE[key]: status = 'not_recommended'
        else: status='unrated' if not grades & (POSITIVE[key] | ALTERNATIVE[key] | NEGATIVE[key]) else 'mixed'
    result = {'status':status, 'grades':sorted(grades)}
    if key in CONDITIONAL and grades & CONDITIONAL[key]:
        result['conditional'] = True
    return result

def evaluate(d, t, threshold=USAGE_THRESHOLD):
    require(type(threshold) is int and 0 < threshold <= 100,'invalid threshold')
    require(d['schema']=='content_integration_v1' and d.get('developmentOnly') is True and d.get('publishUsage') is False,'unsafe source')
    require(all(d['tierSources'][k]['sourceStatus']=='ok' for k in ('gold','jjom','dojo')), 'tier source unhealthy')
    rows=d['families']; require(bool(rows) and len({f['familyId'] for f in rows})==len(rows),'missing/duplicate family')
    require(sum(f['scenario']['slots'] for f in rows)==d['scenario']['slots'] and sum(f['raid']['knownSlots'] for f in rows)==d['raid']['knownSlots'],'incomplete slot totals')
    for k in ('gold','jjom','dojo'):
        require(0<sum(len(f[k]['entries']) for f in rows)==d['tierSources'][k]['entries'],'incomplete tier entries')
    guides, meta = guide_reference(t,rows)
    output=[]
    for f in rows:
        fid=f['familyId']; s=f['scenario']['boards']; lo,hi=f['raid']['adoptionCountRange']
        ev={'scenario':observed(s,s,d['scenario']['boards'],threshold), 'raid':observed(lo,hi,d['raid']['boards'],threshold)}
        ev.update({k:listed(k,f[k]['entries']) for k in ('gold','jjom','dojo')})
        main=[k for k in CONTENTS if ev[k]['status'] in ('observed','core','recommended')]
        secondary=[k for k in CONTENTS if ev[k]['status'] in ('alternative','borderline','mixed')]
        unknown=[k for k in CONTENTS if ev[k]['status']=='unrated']
        n=len(main); base=tier_for_count(n); g=guides.get(fid,[])
        grade=base; basis='observed_breadth'
        # These qualitative categories cannot be inferred from frequency alone.
        # Borrow only explicitly published guide labels; retain independent breadth beside them.
        if g==['S+']: grade,basis='S+','guide_element_leader'
        elif g==['영양실조'] and n<=1: grade,basis='영양실조','guide_early_specialist'
        elif g==['E'] and n==0: grade,basis='E','guide_low_recommendation'
        elif n==0: basis='insufficient_positive_evidence'
        # Fixed-cutoff uncertainty is distinct from changing the cutoff.
        # Missing tier entries and sample frequency are not performance measurements.
        base_possible = n + sum(ev[k]['status']=='borderline' for k in ('scenario','raid'))
        low_cut, high_cut = SENSITIVITY_THRESHOLDS
        listed_count = sum(k in main for k in ('gold','jjom','dojo'))
        sensitivity_lo = listed_count + int(s*100 >= d['scenario']['boards']*high_cut) + int(lo*100 >= d['raid']['boards']*high_cut)
        sensitivity_hi = listed_count + int(s*100 >= d['scenario']['boards']*low_cut) + int(hi*100 >= d['raid']['boards']*low_cut)
        output.append({'breadthCountRange':[n,base_possible],'cutoffSensitivityRange':[sensitivity_lo,sensitivity_hi],'familyId':fid,'grade':grade,'basis':basis,'breadthTier':base,'mainContents':main,'secondaryContents':secondary,'unratedContents':unknown,'guideTiers':g,'evidence':ev})
    return {'schema':'ttugapet_content_breadth_v1','developmentOnly':True,'policyApproved':False,'accuracyVerified':False,'thresholdPct':threshold,'sensitivityThresholdPct':list(SENSITIVITY_THRESHOLDS),'guideReference':meta,'summary':{'families':len(output),'byGrade':dict(Counter(r['grade'] for r in output)),'guideReferenceMatches':sum(r['guideTiers']==[r['grade']] for r in output),'guideReferenceComparable':sum(len(r['guideTiers'])==1 for r in output),'cutoffSensitiveFamilies':sum(tier_for_count(r['cutoffSensitivityRange'][0])!=tier_for_count(r['cutoffSensitivityRange'][1]) for r in output),'fixedCutoffUncertainFamilies':sum(tier_for_count(r['breadthCountRange'][0])!=tier_for_count(r['breadthCountRange'][1]) for r in output)},'families':output,'limitations':['10% is a working sample-adoption criterion, not guide policy or a strength threshold. The sensitivity range uses 5–15% and raid unknown slots, not statistical confidence or measured strength.','Usage combines family members and cannot establish 3T+ strength or 3T→4T improvement.','S+, E and early-specialist labels use guide reference where applicable; they are not independently inferred.','Gold A (shield deck) and jjom A/support A (situational) count as conditional recommendations. B and dojo sub are secondary, while jjom support B and extra are negative source labels, not evidence of use. No listing or low sample use is not proof of poor performance.','A tier is a provisional observed-breadth classification, not a measured strength or final recommendation. No global ordinal ranking.']}

def refresh(scenario,raid,tiers,output):
    paths=[Path(p).resolve() for p in (scenario,raid,tiers)]; output=Path(output).resolve()
    require(output not in paths,'output must not replace input')
    raw=[p.read_bytes() for p in paths]; s,r,t=map(json.loads,raw)
    d=build(s,r,t)
    d['inputSha256']={k:hashlib.sha256(v).hexdigest() for k,v in zip(('scenario','raid','tiers'),raw)}
    result={'schema':'content_refresh_preview_breadth_v1','developmentOnly':True,'publishUsage':False,'accuracyVerified':False,'usageAutoRefreshVerified':False,'integration':d,'evaluation':evaluate(d,t)}
    output.parent.mkdir(parents=True,exist_ok=True)
    tmp=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=output.parent,delete=False) as f:
            tmp=Path(f.name); json.dump(result,f,ensure_ascii=False,separators=(',',':'),allow_nan=False); f.write('\n')
        os.replace(tmp,output)
    finally:
        if tmp and tmp.exists(): tmp.unlink()
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for k in ('scenario','raid','tiers','output'): p.add_argument('--'+k,type=Path,required=True)
    refresh(**vars(p.parse_args()))
