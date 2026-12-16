"""Causal per-ball features and diagnostics for the V5.2 research branch."""
import hashlib
import json

import numpy as np

VERSION = 'features-2'
WINDOW = 200
GROUPS = {
    '基础': ['上期出现', '近5期频率', '近15期频率', '近30期频率', '遗漏（30期封顶）', '短长窗差'],
    '多周期': [f'近{n}期频率' for n in (10, 20, 50, 100, 200)],
    '遗漏分布': ['平均完整遗漏', '最长完整遗漏', '遗漏标准差', '完整间隔占比'],
    '趋势': ['指数加权频率', '线性趋势', '相邻30期频差'],
    '时间序列': ['滞后1期相关', '滞后5期相关'],
    '号码关联': ['平均转移频率', '最高转移频率'],
    '信息量': ['二元信息熵', '相邻期互信息'],
    '稳定性': ['分段频率标准差', '多窗口频率极差'],
}
NAMES = sum(GROUPS.values(), [])
SCHEMA = dict(version=VERSION, window=WINDOW, groups=GROUPS)
FINGERPRINT = hashlib.sha256(json.dumps(SCHEMA, sort_keys=True).encode()).hexdigest()


def core(prior):
    prior = prior[..., -30:]
    short, mid, full = [prior[:, :, -w:].mean(axis=2) for w in (5, 15, 30)]
    gap = np.where(prior.any(axis=2), prior[:, :, ::-1].argmax(axis=2), 30)
    return [prior[:, :, -1], short, mid, full, gap/30, short-full]


def ratio(a, b):
    return np.divide(a, b, out=np.zeros_like(a, dtype=float), where=b > 0)


def gaps(h):
    positions = np.where(h, np.arange(WINDOW), -1)
    previous = np.maximum.accumulate(positions, axis=-1)[..., :-1]
    complete = (positions[..., 1:] >= 0) & (previous >= 0)
    values = np.where(complete, positions[..., 1:] - previous - 1, 0)
    count = complete.sum(axis=-1)
    avg = ratio(values.sum(axis=-1), count)
    variance = ratio((values**2).sum(axis=-1), count) - avg**2
    return [avg/199, values.max(axis=-1)/199, np.sqrt(np.maximum(variance, 0))/199, count/199]


def correlation(h, lag):
    x, y = h[..., :-lag], h[..., lag:]
    a, b = x.mean(-1), y.mean(-1)
    return ratio((x*y).mean(-1)-a*b, np.sqrt(a*(1-a)*b*(1-b)))


def association(h):
    # Use completed transitions only. Take conditioning balls from the last known draw.
    src = h[..., -101:-1]
    dst = h[..., -100:]
    rates = ratio(src @ dst.transpose(0, 2, 1), src.sum(-1, keepdims=True))
    last = h[..., -1:]
    return [ratio((rates*last).sum(1), last.sum(1)), (rates*last).max(1)]


def entropy(p):
    return -p*np.log2(np.maximum(p, 1e-30))


def information(h):
    p = h.mean(-1)
    a, b = h[..., :-1], h[..., 1:]
    x, y, both = a.mean(-1), b.mean(-1), (a*b).mean(-1)
    joint = sum(entropy(np.maximum(v, 0)) for v in (both, x-both, y-both, 1-x-y+both))
    mi = entropy(x)+entropy(1-x)+entropy(y)+entropy(1-y)-joint
    return [entropy(p)+entropy(1-p), np.maximum(mi, 0)]


def block(h):
    values = core(h)
    h = np.ascontiguousarray(h, dtype=np.float64)
    rates = [h[..., -w:].mean(-1) for w in (10, 20, 50, 100, 200)]
    t = np.arange(30)-14.5
    weights = .9**np.arange(29, -1, -1)
    recent = h[..., -30:]
    trend = [recent @ (weights/weights.sum()), recent @ (t/(t@t)),
             recent.mean(-1)-h[..., -60:-30].mean(-1)]
    variability = [h.reshape(*h.shape[:2], 10, 20).mean(-1).std(-1), np.ptp(rates, axis=0)]
    cols = (values + rates + gaps(h) + trend + [correlation(h, lag) for lag in (1, 5)]
            + association(h) + information(h) + variability)
    return np.stack(cols, axis=-1)


def matrix(y):
    # Row i covers y[i:i+200] and targets y[i+200], including one future row.
    prior = np.lib.stride_tricks.sliding_window_view(y, WINDOW, axis=0)
    out = np.empty((*prior.shape[:2], len(NAMES)), dtype=np.float64)
    for start in range(0, len(prior), 96):
        out[start:start+96] = block(prior[start:start+96])
    return out


def correlations(x):
    centered = x.astype(float) - x.mean(axis=0, dtype=float)
    norm = np.linalg.norm(centered, axis=0)
    r = ratio(centered.T @ centered, np.outer(norm, norm))
    return [dict(a=NAMES[i], b=NAMES[j], r=float(np.clip(r[i,j], -1, 1)))
            for i in range(len(norm)) for j in range(i+1, len(norm)) if norm[i]*norm[j] > 0]


def ablate(x, y):
    """Fixed logistic control, refit after dropping each group. No test rows accepted."""
    from sklearn.linear_model import LogisticRegression
    size = y.shape[1]
    cut = (len(y)-200)*size
    flat = x.reshape(-1, len(NAMES))
    labels = y.ravel()

    def loss(columns):
        block = flat[:, columns]
        model = LogisticRegression(C=.2, max_iter=300)
        model.fit(block[:cut], labels[:cut])
        pred = model.predict_proba(block[cut:])[:, 1]
        return float(np.mean((labels[cut:]-pred)**2))

    full = loss(slice(None))
    changes = []
    for group, names in GROUPS.items():
        score = loss([n not in names for n in NAMES])
        changes.append(dict(group=group, brier=score, delta=score-full))
    return dict(full=full, core=loss(slice(0, 6)), changes=changes)
