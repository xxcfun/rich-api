"""Training-center worker. Selection only receives rows before the 200-draw test."""
from importlib.metadata import version
import json
import platform
import sys
from pathlib import Path

import joblib
import numpy as np
from sklearn.base import clone
from sklearn.linear_model import LogisticRegression
from backend import features, train

HOLDOUT = 200
STEP = 100
FOLDS = 3
PACKAGES = ['numpy', 'scipy', 'scikit-learn', 'xgboost', 'lightgbm', 'joblib']


def environment():
    return dict(python=platform.python_version(), platform=platform.platform(),
                packages={name: version(name) for name in PACKAGES}, seed=42)


def splits(n):
    if n < FOLDS*STEP + 100:
        raise ValueError('滚动验证至少需要 100 期初始训练数据')
    return [(end-STEP, end) for end in range(n-(FOLDS-1)*STEP, n+1, STEP)]


def masks(strategy):
    basic = list(range(6))
    yield '基础', basic
    if strategy == 'auto':
        for group, names in list(features.GROUPS.items())[1:]:
            yield '基础 + '+group, basic + [features.NAMES.index(x) for x in names]
        yield '全部特征', list(range(len(features.NAMES)))


def fit(model, x, y):
    return clone(model).fit(x.reshape(-1, x.shape[-1]), y.ravel())


def predict(model, x):
    return model.predict_proba(x.reshape(-1, x.shape[-1]))[:, 1].reshape(x.shape[:-1])


def loss(y, p):
    return float(np.mean((p-y)**2))


def validate(model, x, y):
    scores = []
    for start, end in splits(len(y)):
        fitted = fit(model, x[:start], y[:start])
        scores.append(loss(y[start:end], predict(fitted, x[start:end])))
    return dict(folds=scores, mean=float(np.mean(scores)))


def select(x, y, strategy, step):
    screening = []
    for group, cols in masks(strategy):
        score = validate(LogisticRegression(C=.2, max_iter=300), x[..., cols], y)
        screening.append(dict(group=group, columns=cols, **score))
        step('筛选 '+group)
    winner = min(screening, key=lambda row: row['mean'])
    selected = x[..., winner['columns']]
    search, best = [], {}
    for name, param, model in train.learners():
        trial = dict(name=name, param=param, **validate(model, selected, y))
        search.append(trial)
        if name not in best or trial['mean'] < best[name][0]['mean']:
            best[name] = (trial, model)
        step(name+' '+param)
    return screening, winner, search, best


def dimensions(game):
    if game == 'ssq':
        return [('front', 33, 6), ('back', 16, 1)]
    return [('front', 35, 5), ('back', 12, 2)]


def train_zone(rows, side, size, k, strategy, step):
    y = train.targets(rows, size, k, side == 'front')
    x = features.matrix(y)[:-1]
    y = y[features.WINDOW:]
    screening, winner, search, best = select(x[:-HOLDOUT], y[:-HOLDOUT], strategy, step)
    columns = winner['columns']
    x = x[..., columns]
    models, metrics = {}, []
    truth = y[-HOLDOUT:]
    for name, (trial, model) in best.items():
        frozen = fit(model, x[:-HOLDOUT], y[:-HOLDOUT])
        pred = predict(frozen, x[-HOLDOUT:])
        hits = np.take_along_axis(truth, train.top(pred, k), axis=1).sum(1)
        metrics.append(dict(**trial, brier=loss(truth, pred), hits=float(hits.mean())))
        models[name] = fit(model, x, y)
        step('全量拟合 '+name)
    info = dict(group=winner['group'], features=[features.NAMES[i] for i in columns],
                screening=screening, search=search, metrics=metrics,
                baseline=k/size*(1-k/size))
    return info, dict(models=models, columns=columns)


def inference(bundle, rows):
    result = {}
    for side, size, k in dimensions(bundle['game']):
        target = train.targets(rows[-features.WINDOW:], size, k, side == 'front')
        x = features.matrix(target)[-1][:, bundle[side]['columns']]
        result[side] = []
        for name, model in bundle[side]['models'].items():
            scores = predict(model, x)
            result[side].append(dict(name=name, scores=scores.tolist(),
                                     picks=sorted((train.top(scores, k)+1).tolist())))
    return dict(cutoff=rows[-1]['issue'], **result)


def build(game, rows, strategy, path, progress):
    before = rows[features.WINDOW:-HOLDOUT]
    folds = [dict(train=[before[0]['issue'], before[start-1]['issue']],
                  validation=[before[start]['issue'], before[end-1]['issue']])
             for start, end in splits(len(before))]
    meta = dict(game=game, strategy=strategy, environment=environment(), folds=folds,
                featureHash=features.FINGERPRINT, version='cv-1', count=len(rows),
                test=[rows[-HOLDOUT]['issue'], rows[-1]['issue']])
    bundle = dict(game=game)
    total = 2*(len(list(masks(strategy)))+10+5)
    completed = 0

    def step(label):
        nonlocal completed
        completed += 1
        progress(int(96*completed/total), zone_name+' · '+label)

    for side, size, k in dimensions(game):
        zone_name = ('红球' if side == 'front' else '蓝球') if game == 'ssq' else (
            '前区' if side == 'front' else '后区')
        meta[side], bundle[side] = train_zone(rows, side, size, k, strategy, step)
    progress(97, '保存并复核模型')
    joblib.dump(bundle, path, compress=3)
    expected = inference(bundle, rows)
    if inference(joblib.load(path), rows) != expected:
        raise ValueError('模型保存后复算结果不一致')
    meta['output'] = expected
    return meta


def main():
    path = Path('models.joblib')
    config = json.loads(Path('input.json').read_text())

    def progress(percent, label):
        tmp = Path('progress.tmp')
        tmp.write_text(json.dumps(dict(percent=percent, label=label)))
        tmp.replace('progress.json')

    if config['action'] == 'build':
        result = build(config['game'], config['rows'], config['strategy'], path, progress)
    else:
        if config['packages'] != environment()['packages'] or config['featureHash'] != features.FINGERPRINT:
            raise ValueError('模型环境或特征版本不兼容')
        result = inference(joblib.load(path), config['rows'])
    Path('result.json').write_text(json.dumps(result, allow_nan=False))


if __name__ == '__main__':
    main()
