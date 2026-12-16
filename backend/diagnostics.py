"""Versioned diagnostics over matched historical tests and real joint locks."""
from contextlib import contextmanager
from functools import lru_cache
import json
from math import comb

import numpy as np
from backend import audit, jobs, operations, validation

PROTOCOL = 'diagnostics-1'
HISTORY = 100
LIVE = 30
TRACK = 12


@contextmanager
def database():
    with audit.database() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS diagnoses(
            game TEXT, cutoff TEXT, protocol TEXT, payload TEXT,
            PRIMARY KEY(game, cutoff, protocol))''')
        yield db


@lru_cache(maxsize=16)
def differences(size, k, n):
    # Difference of two independent n-draw totals under uniform draws.
    p = np.array([comb(k,i)*comb(size-k,k-i)/comb(size,k) for i in range(k+1)])
    total = np.array([1.])
    for _ in range(n):
        total = np.convolve(total,p)
    pmf = np.convolve(total,total[::-1])
    mass = np.bincount(np.abs(np.arange(len(pmf))-n*k), weights=pmf)
    return np.minimum(1,np.cumsum(mass[::-1])[::-1])


def compare(hits, n, size, k):
    if len(hits) < 2*n:
        return None
    before = sum(hits[-2*n:-n])
    after = sum(hits[-n:])
    return dict(before=before/n, after=after/n, change=(after-before)/n,
                p=float(differences(size,k,n)[abs(after-before)]))


def adjust(entries):
    if not entries:
        return
    # 30 comparisons per game and source. Protect both games and both sources.
    for item, p in zip(entries, validation.holm([e['p'] for e in entries])):
        item['adjusted'] = min(1., float(p)*4)
        item['alert'] = item['adjusted']<.05


def similar(rows, side, size, k, window):
    matrix = np.zeros((len(rows),size), dtype=np.int32)
    for i,r in enumerate(rows):
        values = r['redBalls'] if side=='front' else [r['blueBall']]+(
            [r['blueBall2']] if 'blueBall2' in r else [])
        matrix[i,np.array(values)-1] = 1
    cumulative = np.vstack([np.zeros(size,dtype=int),matrix.cumsum(axis=0)])
    counts = cumulative[window:]-cumulative[:-window]
    # Exclude every candidate touching the reference period.
    distance = np.abs(counts[:-window]-counts[-1]).sum(axis=1)
    starts = []
    for start in np.argsort(distance,kind='stable').tolist():
        if all(abs(start-prev)>=window for prev in starts):
            starts.append(start)
        if len(starts)==5:
            break
    return dict(reference=[rows[-window]['issue'],rows[-1]['issue']],
                matches=[dict(first=rows[i]['issue'],last=rows[i+window-1]['issue'],
                              similarity=1-float(distance[i])/(2*k*window))
                         for i in starts])


def agreement(picks, side, k):
    groups = [set(p[side]) for p in picks]
    if len(groups)!=15 or any(len(g)!=k for g in groups):
        raise ValueError('联合登记号码不完整')
    matrix = [[len(a&b) for b in groups] for a in groups]
    values = [matrix[i][j] for i in range(15) for j in range(i)]
    return dict(k=k, matrix=matrix, mean=sum(values)/(len(values)*k), identical=values.count(k),
                disjoint=values.count(0))


def track(study, previous, side):
    current = study[side]['study']
    recent = [d for d in previous if d['featureHash']==study['featureSet']['fingerprint']]
    snapshots = [{v['feature']:v['delta'] for v in d[side]['tracking']['values']} for d in recent]
    values = []
    for v in current['importance']:
        series = [s[v['feature']] for s in snapshots]+[v['delta']]
        values.append(dict(**v, series=series, positive=sum(x>0 for x in series)))
    return dict(cutoffs=[d['cutoff'] for d in recent]+[study['test'][1]],values=values,
                groups=current['ablation']['changes'])


def narrative(zone, count):
    models=zone['models']
    winners=sum(m['adjusted']<.05 for m in models)
    drift=sum(m['historical']['alert'] for m in models)
    live=sum(bool(m['live'] and m['live']['alert']) for m in models)
    best=max(models,key=lambda m:m['mean'])
    return [
        f"历史期均命中最高为 {best['name']}（{best['mean']:.3f}），随机期望 {zone['expected']:.3f}。"
        + (f'{winners} 个模型通过校正后的历史检验。' if winners else '校正后没有模型显著优于随机基准。'),
        f'前后各 100 期对比，{drift} 个模型触发历史变化提醒。'
        + (f'前瞻仅有 {count} 期，还需 {2*LIVE-count} 期才能比较。' if count<2*LIVE
           else f'最近两段各 30 期的前瞻比较有 {live} 个变化提醒。'),
        f"本期 105 对模型中，{zone['agreement']['identical']} 对选取集合相同，"
        f"{zone['agreement']['disjoint']} 对完全不重合。重合程度不能说明预测准确性。"
    ]


def build(game,rows,checksum,validation_data,study,previous):
    report = validation_data['report']
    cutoff = rows[-1]['issue']
    if not report or not study or report['hash']!=checksum or study['hash']!=checksum:
        raise ValueError('统一回测或特征实验与当前档案不一致')
    if report['issues']!=[r['issue'] for r in rows[-200:]] or study['test'][1]!=cutoff:
        raise ValueError('报告截止期错位')
    picks = validation_data['locked']
    valid = [r for r in validation_data['forward']['records'] if r['outcome'] and
             r['outcome']['eligible'] and r['target']<=cutoff]
    result = dict(game=game,hash=checksum,cutoff=cutoff,protocol=PROTOCOL,created=operations.stamp(),
                  featureHash=study['featureSet']['fingerprint'],run=study['run'],
                  history=[report['issues'][i] for i in (0,99,100,199)], count=len(valid),
                  liveRange=[valid[i]['target'] for i in (-60,-31,-30,-1)] if len(valid)>=60 else [])
    dlt=game=='dlt'
    for side,size,k in [('front',35 if dlt else 33,5 if dlt else 6),('back',12 if dlt else 16,2 if dlt else 1)]:
        zone=report[side]
        models=[]
        if [m['name'][:3] for m in zone['models']] != [p['name'][:3] for p in picks]:
            raise ValueError('锁定预测与复验模型不匹配')
        for m in zone['models']:
            actual = [r['outcome'][side][m['name'][:3]] for r in valid]
            models.append(dict(name=m['name'],mean=m['mean'],adjusted=m['adjusted'],spread=m['spread'],
                               historical=compare(m['hits'],HISTORY,size,k),
                               live=compare(actual,LIVE,size,k)))
        result[side] = dict(models=models,expected=zone['expected'],
                            agreement=agreement(picks,side,k),tracking=track(study,previous,side),
                            similar={str(n):similar(rows,side,size,k,n) for n in (10,30,50)})
    for source in ('historical','live'):
        adjust([m[source] for side in ('front','back') for m in result[side]['models'] if m[source]])
    for side in ('front','back'):
        result[side]['conclusions']=narrative(result[side],len(valid))
    return result


def summary(data):
    if not data:
        return None
    zones=[data['front'],data['back']]
    return dict(cutoff=data['cutoff'], count=data['count'],
                alerts=sum(int(bool(m[s] and m[s]['alert'])) for z in zones
                           for m in z['models'] for s in ('historical','live')),
                front=zones[0]['conclusions'],back=zones[1]['conclusions'])


def generate(game, archive):
    with operations.task(jobs.CACHE,game,'模型诊断') as event, jobs.writing:
        raw,rows=archive(game)
        checksum=operations.checksum(raw)
        cutoff=rows[-1]['issue']
        with database() as db:
            stored=db.execute('SELECT payload FROM diagnoses WHERE game=? AND cutoff=? AND protocol=?',
                              (game,cutoff,PROTOCOL)).fetchone()
            if stored:
                if json.loads(stored[0])['hash']!=checksum:
                    raise ValueError('诊断快照摘要不一致')
                event['detail']=f'{cutoff} · 复用诊断快照'
                return
            previous=[json.loads(r[0]) for r in db.execute('''SELECT payload FROM diagnoses
                WHERE game=? AND protocol=? AND cutoff<? ORDER BY cutoff DESC LIMIT ?''',
                (game,PROTOCOL,cutoff,TRACK-1))][::-1]
        data=build(game,rows,checksum,audit.read(game,cutoff),jobs.report(game),previous)
        with database() as db:
            db.execute('INSERT INTO diagnoses VALUES(?,?,?,?)',
                       (game,cutoff,PROTOCOL,json.dumps(data,ensure_ascii=False,allow_nan=False)))
        event['detail']=f"{cutoff} · {summary(data)['alerts']} 项变化提醒"


def read(game, cutoff=None):
    with database() as db:
        periods=[r[0] for r in db.execute(
            'SELECT cutoff FROM diagnoses WHERE game=? AND protocol=? ORDER BY cutoff DESC',
            (game,PROTOCOL))]
        if not cutoff and periods:
            cutoff=periods[0]
        row=db.execute('SELECT payload FROM diagnoses WHERE game=? AND protocol=? AND cutoff=?',
                       (game,PROTOCOL,cutoff)).fetchone()
    return dict(cutoffs=periods, report=json.loads(row[0]) if row else None)
