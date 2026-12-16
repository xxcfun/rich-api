"""One isolated, deterministic historical experiment. Input comes from the validated archive."""
import json
import sys
import numpy as np

from backend.registry import VERSION
from backend import features as lab

FEATURES = lab.GROUPS['基础']


def features(y):
    prior = np.lib.stride_tricks.sliding_window_view(y, 30, axis=0)[:-1]
    return np.stack(lab.core(prior), axis=2)


def learners():
    from sklearn.linear_model import LogisticRegression
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.neural_network import MLPClassifier
    from xgboost import XGBClassifier
    from lightgbm import LGBMClassifier

    for depth in (2, 4):
        common = dict(n_estimators=36, max_depth=depth, n_jobs=1, random_state=42)
        yield 'M09 逻辑回归', 'C='+str(depth/10), LogisticRegression(C=depth/10)
        yield 'M10 随机森林', f'深度 {depth}', RandomForestClassifier(**common)
        yield 'M11 XGBoost', f'深度 {depth}', XGBClassifier(**common)
        yield 'M12 LightGBM', f'深度 {depth}', LGBMClassifier(**common, verbosity=-1, force_col_wise=True)
        yield 'M13 神经网络', f'隐藏层 {depth*4}', MLPClassifier(
            hidden_layer_sizes=(depth*4,), max_iter=60, random_state=42, batch_size=512)


def top(scores, k):
    # Stable sorting resolves ties by ascending ball number in both paths.
    return np.argsort(-scores, axis=-1, kind='stable')[..., :k]


def refit(models, flat, labels, upcoming):
    from sklearn.base import clone
    return np.stack([clone(model).fit(flat, labels.ravel()).predict_proba(upcoming)[:, 1]
                     for model in models])


def targets(rows, size, k, front):
    y = np.zeros((len(rows), size), dtype=np.float32)
    for i, row in enumerate(rows):
        balls = row['redBalls'] if front else [row['blueBall']] + (
            [row['blueBall2']] if k == 2 else [])
        y[i, np.array(balls)-1] = 1
    return y


def zone(rows, size, k, front, study=False):
    y = targets(rows, size, k, front)
    windows = features(np.vstack([y, np.zeros_like(y[:1])]))
    result = evaluate(windows, y[30:], k, FEATURES, production=True)
    if study:
        extended = lab.matrix(y)
        labels = y[lab.WINDOW:]
        control = evaluate(extended[..., :6], labels, k, FEATURES)
        candidate = evaluate(extended, labels, k, lab.NAMES)
        pairs = lab.correlations(extended[:-401].reshape(-1, len(lab.NAMES)))
        result['study'] = dict(
            control=control['results'], candidate=candidate['results'],
            importance=candidate['importance'],
            pairs=sorted(pairs, key=lambda pair: -abs(pair['r'])),
            ablation=lab.ablate(extended[:-201], labels[:-200]),
            latest=extended[-1].tolist())
    return result


def evaluate(windows, y, k, names, production=False, capture=None):
    x = windows[:-1]
    size = y.shape[1]
    flat = x.reshape(-1, x.shape[-1])
    cut = (len(y)-400)*size
    truth = y[-200:]
    rng = np.random.default_rng(42)

    def metrics(pred):
        picks = top(pred, k)
        return dict(brier=float(np.mean((truth-pred)**2)),
                    hits=float(np.take_along_axis(truth, picks, axis=1).sum(axis=1).mean()))

    best = {}
    for name, param, model in learners():
        model.fit(flat[:cut], y[:-400].ravel())
        validation = model.predict_proba(flat[cut:-200*size])[:, 1]
        loss = float(np.mean((validation-y[-400:-200].ravel())**2))
        if name not in best or best[name][0] > loss:
            best[name] = (loss, param, model)
    models = [entry[2] for entry in best.values()]

    def predict(block):
        return np.stack([model.predict_proba(block)[:, 1].reshape(-1, size)
                         for model in models])

    validation = flat[cut:-200*size]
    series = predict(flat[cut:])
    base = series[:, :200].mean(axis=0)
    importance = []
    for j, name in enumerate(names if capture is None else []):
        shuffled = validation.copy()
        shuffled[:, j] = rng.permutation(shuffled[:, j])
        perturbed = predict(shuffled).mean(axis=0)
        delta = np.mean((perturbed-y[-400:-200])**2 - (base-y[-400:-200])**2)
        importance.append(dict(feature=name, delta=float(delta)))

    weights = rolling_weights(series, y[-400:])
    dynamic = (weights[:, :-1, None] * series[:, 200:]).sum(axis=0)
    # Selected parameters are fixed. No full-history fit enters the research metrics.
    live = refit(models, flat, y, windows[-1]) if production else None
    results = []

    def add(name, choice, values, scores, **extra):
        if capture is not None:
            capture[name] = values.copy()
        item = dict(name=name, choice=choice, **metrics(values), **extra)
        if scores is not None:
            picks = top(scores, k) + 1
            item.update(scores=scores.tolist(), picks=sorted(picks.tolist()))
        results.append(item)

    for i, (name, (loss, param, _)) in enumerate(best.items()):
        add(name, param, series[i, 200:], live[i] if production else None,
            validation=loss, weight=float(weights[i, -1]))
    add('M14 等权融合', '五模型平均', series[:, 200:].mean(axis=0),
        live.mean(axis=0) if production else None)
    add('M15 动态融合', '近60期误差加权', dynamic,
        weights[:, -1] @ live if production else None)
    return dict(results=results, importance=importance,
                theoretical=dict(hits=k*k/size, brier=k/size*(1-k/size)))


def rolling_weights(predictions, actual):
    # Columns correspond to the 200 test draws and one unseen draw.
    losses = ((predictions-actual)**2).mean(axis=2)
    windows = np.lib.stride_tricks.sliding_window_view(losses, 60, axis=1)
    recent = windows[:, -201:].mean(axis=2)
    weights = np.exp(-1000 * (recent - recent.min(axis=0)))
    return weights / weights.sum(axis=0)


def experiment(game, rows):
    if len(rows) < lab.WINDOW + 500:
        raise ValueError('训练数据不足')
    dlt = game == 'dlt'
    return dict(game=game, version=VERSION, features=FEATURES, total=len(rows),
                featureSet=dict(**lab.SCHEMA, fingerprint=lab.FINGERPRINT,
                                train=[rows[lab.WINDOW]['issue'], rows[-401]['issue']]),
                train=[rows[30]['issue'], rows[-401]['issue']],
                productionTrain=[rows[30]['issue'], rows[-1]['issue']],
                tieBreak='ascending',
                validation=[rows[-400]['issue'], rows[-201]['issue']],
                test=[rows[-200]['issue'], rows[-1]['issue']],
                front=zone(rows, 35 if dlt else 33, 5 if dlt else 6, True, study=True),
                back=zone(rows, 12 if dlt else 16, 2 if dlt else 1, False, study=True))


if __name__ == '__main__':
    print(json.dumps(experiment(*json.load(sys.stdin)), allow_nan=False))
