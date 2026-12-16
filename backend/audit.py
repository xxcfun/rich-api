"""Persist matched backtests and first-only joint registrations in the research DB."""
from contextlib import contextmanager
import json
import subprocess
import sys
from threading import Lock

from backend import jobs, operations, registry

PROTOCOL = 'matched-1'
locks = {g: Lock() for g in jobs.states}


@contextmanager
def database():
    with registry.database(jobs.CACHE) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS audits(
            game TEXT, cutoff TEXT, protocol TEXT, hash TEXT, report TEXT,
            PRIMARY KEY(game,cutoff,protocol))''')
        db.execute('''CREATE TABLE IF NOT EXISTS joint(
            game TEXT, cutoff TEXT, created TEXT, run INTEGER, picks TEXT,
            target TEXT, outcome TEXT, PRIMARY KEY(game,cutoff))''')
        yield db


def settle(db, game, rows):
    following = {a['issue']: b for a,b in zip(rows,rows[1:])}
    pending = db.execute('SELECT cutoff,created,picks FROM joint WHERE game=? AND target IS NULL',
                         (game,)).fetchall()
    for cutoff, created, data in pending:
        row = following.get(cutoff)
        if not row:
            continue
        outcome = dict(date=row['date'], eligible=row['date']>created[:10])
        if outcome['eligible']:
            actual = dict(front=row['redBalls'], back=[row['blueBall']])
            if game=='dlt':
                actual['back'].append(row['blueBall2'])
            for side, balls in actual.items():
                outcome[side] = {m['name'][:3]: len(set(balls).intersection(m[side]))
                                 for m in json.loads(data)}
        db.execute('UPDATE joint SET target=?,outcome=? WHERE game=? AND cutoff=? AND target IS NULL',
                   (row['issue'],json.dumps(outcome),game,cutoff))


def register(db, game, cutoff, report, created):
    source = db.execute('''SELECT r.id,r.payload FROM ledger l JOIN runs r ON l.run=r.id
        WHERE l.game=? AND l.cutoff=?''',(game,cutoff)).fetchone()
    if not source:
        raise ValueError('当前截止期缺少首次预测记录')
    original = json.loads(source[1])
    if original['hash'] != report['hash']:
        raise ValueError('首次预测与历史摘要不一致')
    picks = list(report['nextClassic'])
    for a,b in zip(original['front']['results'], original['back']['results']):
        if a['name'] != b['name']:
            raise ValueError('分区模型不一致')
        picks.append(dict(name=a['name'], front=a['picks'], back=b['picks']))
    if [m['name'][:3] for m in picks] != [f'M{i:02}' for i in range(1,16)]:
        raise ValueError('登记模型不完整')
    db.execute('INSERT OR IGNORE INTO joint(game,cutoff,created,run,picks) VALUES(?,?,?,?,?)',
               (game,cutoff,created,source[0],json.dumps(picks)))


def run(game, archive):
    with locks[game], operations.task(jobs.CACHE, game, '统一统计验证') as event:
        raw, rows = archive(game)
        cutoff = rows[-1]['issue']
        checksum = operations.checksum(raw)
        with jobs.writing, database() as db:
            settle(db,game,rows)
            existing = db.execute('SELECT hash FROM audits WHERE game=? AND cutoff=? AND protocol=?',
                                  (game,cutoff,PROTOCOL)).fetchone()
            if existing:
                if existing[0]!=checksum:
                    raise ValueError('已归档的历史摘要不一致')
                event['detail'] = f'{cutoff} · 复用同版报告'
                return
        with jobs.training:
            process = subprocess.run([sys.executable,'-m','backend.validation'], env=jobs.worker_env(),
                                     cwd=jobs.ROOT, input=json.dumps([game,rows]), text=True,
                                     stdout=subprocess.PIPE, check=True, timeout=300)
        data = json.loads(process.stdout)
        with jobs.writing, database() as db:
            if archive(game)[0]!=raw or data['issues']!=[r['issue'] for r in rows[-200:]]:
                raise ValueError('验证期间档案变更或期号错位')
            data.update(hash=checksum, protocol=PROTOCOL, created=operations.stamp(),
                        mlVersion=registry.VERSION)
            register(db, game, cutoff, data, data['created'])
            db.execute('INSERT INTO audits VALUES(?,?,?,?,?)',
                       (game,cutoff,PROTOCOL,checksum,json.dumps(data,allow_nan=False)))
        event['detail'] = f'{cutoff} · 15 个模型 · 200 期'


def prospective(db, game):
    records = [dict(cutoff=c, created=d, run=r, target=t, outcome=json.loads(o) if o else None)
               for c,d,r,t,o in db.execute('''SELECT cutoff,created,run,target,outcome FROM joint
                   WHERE game=? ORDER BY cutoff''', (game,))]
    valid = [r for r in records if r['outcome'] and r['outcome']['eligible']]
    summary = dict(count=len(valid), pending=sum(not r['target'] for r in records), records=records)
    summary['excluded'] = len(records)-len(valid)-summary['pending']
    for side in ['front','back']:
        values = []
        if valid:
            for name in valid[0]['outcome'][side]:
                hits = [r['outcome'][side][name] for r in valid]
                values.append(dict(name=name,mean=sum(hits)/len(hits),
                                   recent=sum(hits[-30:])/len(hits[-30:]),
                                   last100=sum(hits[-100:])/len(hits[-100:])))
        summary[side] = values
    return summary


def read(game, cutoff=None):
    with database() as db:
        versions = [r[0] for r in db.execute(
            'SELECT cutoff FROM audits WHERE game=? AND protocol=? ORDER BY cutoff DESC',
            (game,PROTOCOL))]
        if not cutoff and versions:
            cutoff = versions[0]
        row = db.execute('SELECT report FROM audits WHERE game=? AND cutoff=? AND protocol=?',
                         (game,cutoff,PROTOCOL)).fetchone()
        lock = db.execute('SELECT picks FROM joint WHERE game=? AND cutoff=?',(game,cutoff)).fetchone()
        return dict(cutoffs=versions, report=json.loads(row[0]) if row else None,
                    locked=json.loads(lock[0]) if lock else [], forward=prospective(db,game),
                    running=locks[game].locked())
