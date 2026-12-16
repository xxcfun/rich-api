"""Matched 200-draw historical tests. Never fit on the evaluation targets."""
import json
from math import comb
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np
from backend import train

N = 200
REPEATS = 10000
BOOT = 5000
BLOCK = 10
SEED = 5401


def traditional(game, rows):
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp)/'unified.cjs'
        subprocess.run(['node_modules/.bin/esbuild', 'scripts/unified.ts', '--bundle',
                        '--platform=node', '--log-level=error', '--outfile='+str(output)],
                       check=True, timeout=30)
        raw = subprocess.run(['node', str(output)], check=True, timeout=150,
                             input=json.dumps(dict(game=game, rows=rows[-N-30:])),
                             text=True, stdout=subprocess.PIPE)
        return json.loads(raw.stdout)


def null_tail(size, k, n):
    # Under an independent uniform draw, any fixed-size selection using past
    # data has the same conditional hypergeometric distribution.
    pmf = np.array([comb(k,h)*comb(size-k,k-h)/comb(size,k) for h in range(k+1)])
    total = np.array([1.])
    for _ in range(n):
        total = np.convolve(total, pmf)
    return np.minimum(1, np.cumsum(total[::-1])[::-1])


def holm(p):
    order = np.argsort(p)
    adjusted = np.zeros(len(p))
    previous = 0.
    for rank, i in enumerate(order):
        previous = max(previous, min(1., (len(order)-rank)*p[i]))
        adjusted[i] = previous
    return adjusted


def bootstrap(n, rng):
    # Use the same circular blocks for every model within the zone.
    starts = rng.integers(0, n, (BOOT, n//BLOCK, 1))
    return ((starts+np.arange(BLOCK)) % n).reshape(BOOT, n)


def calibration(y, pred):
    if pred.shape != y.shape or not np.isfinite(pred).all() or np.any((pred<0)|(pred>1)):
        raise ValueError('概率矩阵异常')
    # Fixed 1 percentage-point bins, including 1 in the last bin.
    index = np.minimum(99, np.floor(pred*100).astype(int))
    bins = []
    for i in np.unique(index):
        mask = index == i
        bins.append(dict(lo=int(i), count=int(mask.sum()), probability=float(pred[mask].mean()),
                         observed=float(y[mask].mean())))
    ece = sum(b['count']*abs(b['probability']-b['observed']) for b in bins)/y.size
    return dict(bins=bins, ece=ece, brier=float(((pred-y)**2).mean()))


def summarize(name, hits, tail, sample, reference):
    means = hits[sample].mean(axis=1)
    quarters = hits.reshape(4, -1).mean(axis=1)
    return dict(name=name, mean=float(hits.mean()), gain=float(hits.mean()-reference),
                interval=np.quantile(means,[.025,.975]).tolist(), p=float(tail[hits.sum()]),
                quarters=quarters.tolist(), spread=float(quarters.std()), hits=hits.tolist())


def zone(rows, side, size, k, tickets, seed):
    y = train.targets(rows, size, k, side=='front')
    actual = y[-N:]
    windows = train.features(np.vstack([y, np.zeros_like(y[:1])]))
    predictions = {}
    result = train.evaluate(windows, y[30:], k, train.FEATURES, capture=predictions)
    reference = k*k/size
    rng = np.random.default_rng(seed)
    random = rng.hypergeometric(k, size-k, k, size=(REPEATS,N)).mean(axis=1)
    tail, sample = null_tail(size,k,N), bootstrap(N,rng)
    entries = []

    def add(name, picks):
        if picks.shape != (N,k) or np.any((picks<0)|(picks>=size)) or np.any(
                np.diff(np.sort(picks, axis=1), axis=1)==0):
            raise ValueError('回测号码校验失败')
        hits = np.take_along_axis(actual,picks,axis=1).sum(axis=1).astype(int)
        item = summarize(name,hits,tail,sample,reference)
        entries.append(item)
        return item

    for strategy in tickets:
        add(strategy['name'], np.array([d[side] for d in strategy['tickets'][:-1]])-1)
    for model in result['results']:
        values = predictions[model['name']]
        item = add(model['name'],train.top(values,k))
        item['calibration'] = calibration(actual,values)
        item['choice'] = model['choice']
    if [e['name'][:3] for e in entries] != [f'M{i:02}' for i in range(1,16)]:
        raise ValueError('模型清单不完整')
    return dict(models=entries, expected=reference, baselineBrier=k/size*(1-k/size),
                simulated=float(random.mean()), randomRange=np.quantile(random,[.025,.975]).tolist())


def analyze(game, rows):
    if len(rows)<700:
        raise ValueError('历史档案不足')
    classic = traditional(game,rows)
    dlt = game=='dlt'
    seed = SEED + 2*int(dlt)
    front = zone(rows,'front',35 if dlt else 33,5 if dlt else 6,classic['output'],seed)
    back = zone(rows,'back',12 if dlt else 16,2 if dlt else 1,classic['output'],seed+1)
    family = front['models']+back['models']
    # Holm within each game, Bonferroni across the two games.
    for item, adjusted in zip(family,holm([m['p'] for m in family])):
        item['adjusted'] = min(1., 2*float(adjusted))
    return dict(game=game, front=front, back=back, engine=classic['version'],
                strategySeed=classic['seed'], seeds=[seed,seed+1], bootstrap=BOOT,
                block=BLOCK, repeats=REPEATS, issues=[r['issue'] for r in rows[-N:]],
                train=[rows[30]['issue'],rows[-401]['issue']],
                validation=[rows[-400]['issue'],rows[-201]['issue']],
                nextClassic=[dict(name=m['name'], **m['tickets'][-1]) for m in classic['output']])


if __name__=='__main__':
    print(json.dumps(analyze(*json.load(sys.stdin)), allow_nan=False))
