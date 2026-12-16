"""Read the official archives and locked research results. Never rank unlocked picks."""
from contextlib import contextmanager
import json

from backend import audit, center, jobs, operations, diagnostics


@contextmanager
def reports():
    with audit.database() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS briefings(
            game TEXT, period TEXT, payload TEXT, PRIMARY KEY(game,period))''')
        yield db


def latest_tasks(game):
    with operations.log_db(jobs.CACHE) as db:
        rows = db.execute("""SELECT * FROM events WHERE id IN
            (SELECT max(id) FROM events WHERE game IN (?, 'all') GROUP BY task)
            ORDER BY id DESC""", (game,)).fetchall()
    return [dict(row) for row in rows]


def summary(game, archive):
    raw, rows = archive(game)
    return dict(game=game, total=len(rows), first=rows[0]['issue'], latest=rows[-1],
                hash=operations.checksum(raw))


def quality(info, report, study, tasks):
    warnings = []
    if not report or report['hash'] != info['hash']:
        warnings.append('统一回测未覆盖当前档案')
    if not study or study['hash'] != info['hash']:
        warnings.append('特征报告未覆盖当前档案')
    sync = next((t for t in tasks if t['task']=='官方同步'), None)
    if not sync:
        warnings.append('暂无官方同步记录')
    elif sync['state'] in ('失败', '中断'):
        warnings.append('最近同步未完成，显示本地快照')
    return warnings


def leaders(report):
    if not report:
        return {}
    result = {}
    for side in ('front','back'):
        zone = report[side]
        best = max(zone['models'], key=lambda model:model['mean'])
        result[side] = dict(name=best['name'], mean=best['mean'], expected=zone['expected'],
                            significant=sum(m['adjusted'] < .05 for m in zone['models']))
    return result


def brief(period, created, info, rows, records, report, warnings):
    # Count by draw date, never by the date a delayed draw arrived.
    draws = [r for r in rows if r['date'].startswith(period)]
    settled = [r for r in records if r['outcome'] and r['outcome']['date'].startswith(period)]
    eligible = [r['outcome'] for r in settled if r['outcome']['eligible']]
    scores = {}
    for side in ('front','back'):
        scores[side] = []
        if eligible:
            for name in eligible[0][side]:
                mean = sum(r[side][name] for r in eligible)/len(eligible)
                scores[side].append(dict(name=name, mean=mean))
            scores[side].sort(key=lambda m: -m['mean'])
    return dict(period=period, created=created, archive=info, draws=draws, warnings=warnings,
                locked=sum(r['created'].startswith(period) for r in records),
                evaluated=len(eligible), excluded=len(settled)-len(eligible), scores=scores,
                history=leaders(report), test=([report['issues'][0],report['issues'][-1]] if report else []))


def publish(game, archive):
    with operations.task(jobs.CACHE,game,'研究简报') as event, jobs.writing:
        created = operations.stamp()
        info = summary(game, archive)
        rows = archive(game)[1]
        validation = audit.read(game)
        report = validation['report']
        warnings = quality(info,report,jobs.report(game),latest_tasks(game))
        review = diagnostics.read(game,info['latest']['issue'])['report']
        diagnosis = diagnostics.summary(review) if review and review['hash']==info['hash'] else None
        with reports() as db:
            for period in (created[:10],created[:7]):
                data = brief(period,created,info,rows,validation['forward']['records'],report,warnings)
                data['diagnosis'] = diagnosis
                db.execute('INSERT OR REPLACE INTO briefings VALUES(?,?,?)',
                           (game,period,json.dumps(data,ensure_ascii=False,allow_nan=False)))
        event['detail'] = f"{created[:10]} 日报 · {created[:7]} 月报"


def get_brief(game, period):
    with reports() as db:
        row = db.execute('SELECT payload FROM briefings WHERE game=? AND period=?',
                         (game,period)).fetchone()
    return json.loads(row[0]) if row else None


def view(game, archive, enabled):
    info = summary(game,archive)
    archives = [info]
    for other in jobs.states:
        if other != game:
            try:
                archives.append(summary(other,archive))
            except Exception:
                archives.append(dict(game=other, error='历史库校验失败'))
    tasks = latest_tasks(game)
    validation = audit.read(game)
    report = validation['report']
    study = jobs.report(game)
    features = {}
    if study:
        for side in ('front','back'):
            features[side] = sorted(study[side].get('study',{}).get('importance',[]),
                                    key=lambda item: -item['delta'])
    with reports() as db:
        periods = [r[0] for r in db.execute(
            'SELECT period FROM briefings WHERE game=? ORDER BY period DESC',(game,))]
    models = center.status(game)
    review = diagnostics.read(game,info['latest']['issue'])['report']
    return dict(game=game, archives=archives, tasks=tasks, periods=periods,
                diagnosis=diagnostics.summary(review) if review and review['hash']==info['hash'] else None,
                warnings=quality(info,report,study,tasks), features=features,
                featureCutoff=study['test'][1] if study else None,
                nextCheck=jobs.next_check(jobs.now()).isoformat() if enabled else None,
                active=models['active'], training=models['task'], versions=len(models['versions']),
                history=report, forward=validation['forward'], created=operations.stamp())
