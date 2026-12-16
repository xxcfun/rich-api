"""Append-only training snapshots. First run per cutoff owns the forward record."""
from contextlib import contextmanager, closing
import json
import sqlite3

VERSION = 'ml-5'


@contextmanager
def database(folder):
    folder.mkdir(exist_ok=True)
    with closing(sqlite3.connect(folder / 'research.sqlite3')) as db, db:
        db.execute('''CREATE TABLE IF NOT EXISTS runs(
            id INTEGER PRIMARY KEY, game TEXT, cutoff TEXT, created TEXT, payload TEXT)''')
        db.execute('''CREATE TABLE IF NOT EXISTS ledger(
            game TEXT, cutoff TEXT, run INTEGER, target TEXT, outcome TEXT,
            PRIMARY KEY(game, cutoff))''')
        yield db


def save(folder, data):
    game, cutoff = data['game'], data['test'][1]
    with database(folder) as db:
        run = db.execute('INSERT INTO runs(game,cutoff,created,payload) VALUES(?,?,?,?)',
                         (game, cutoff, data['created'], json.dumps(data, allow_nan=False))).lastrowid
        db.execute('INSERT OR IGNORE INTO ledger(game,cutoff,run) VALUES(?,?,?)',
                   (game, cutoff, run))
    return dict(data, run=run)


def get(folder, game, run=None):
    with database(folder) as db:
        record = db.execute('''SELECT id,payload FROM runs WHERE game=?
            AND (? IS NULL OR id=?) ORDER BY id DESC LIMIT 1''', (game, run, run)).fetchone()
        if not record:
            return None
        data = dict(json.loads(record[1]), run=record[0])
        if data.get('featureSet', {}).get('version') == 'features-1':
            data['featureSet']['invalid'] = '遗漏窗口有误，扩展实验已作废'
            for side in ['front', 'back']:
                data[side].pop('study', None)
        return data


def score(zone, balls):
    actual = set(balls)
    result = []
    for model in zone['results']:
        values = model['scores']
        loss = sum((p - (i in actual))**2 for i, p in enumerate(values, 1)) / len(values)
        result.append(dict(name=model['name'], hits=len(actual.intersection(model['picks'])),
                           brier=loss))
    return result


def settle(folder, game, rows):
    following = {a['issue']: b for a, b in zip(rows, rows[1:])}
    with database(folder) as db:
        pending = db.execute('''SELECT l.cutoff,r.created,r.payload FROM ledger l
            JOIN runs r ON r.id=l.run WHERE l.game=? AND l.target IS NULL''', (game,)).fetchall()
        settled = []
        for cutoff, created, raw in pending:
            row = following.get(cutoff)
            if not row:
                continue
            settled.append(row['issue'])
            data = json.loads(raw)
            outcome = dict(date=row['date'], eligible=row['date'] > created[:10])
            if outcome['eligible']:
                back = [row['blueBall']]
                if game == 'dlt':
                    back.append(row['blueBall2'])
                outcome.update(front=score(data['front'], row['redBalls']),
                               back=score(data['back'], back))
            db.execute('''UPDATE ledger SET target=?, outcome=?
                WHERE game=? AND cutoff=? AND target IS NULL''',
                       (row['issue'], json.dumps(outcome), game, cutoff))

        return settled

def research(folder, game, limit=30, offset=0):
    with database(folder) as db:
        runs = db.execute('''SELECT id,r.cutoff,created,run,target,outcome FROM runs r
            LEFT JOIN ledger l ON r.id=l.run WHERE r.game=? ORDER BY id DESC LIMIT ? OFFSET ?''',
                          (game, limit, offset)).fetchall()
        total = db.execute('SELECT count(*) FROM runs WHERE game=?', (game,)).fetchone()[0]
        graded = [json.loads(row[0]) for row in db.execute(
            'SELECT outcome FROM ledger WHERE game=? AND target IS NOT NULL ORDER BY target DESC',
            (game,))]
    valid = [r for r in graded if r['eligible']]

    def ranking(side):
        stats = {}
        for row in valid:
            for item in row[side]:
                stats.setdefault(item['name'], []).append(item)
        result = []
        for name, items in stats.items():
            def mean(key, sample):
                return sum(i[key] for i in sample) / len(sample)
            result.append(dict(name=name, count=len(items), hits=mean('hits', items),
                               brier=mean('brier', items), recent=mean('brier', items[:30])))
        return sorted(result, key=lambda r: r['brier'])

    return dict(total=total, count=len(valid), excluded=len(graded)-len(valid),
                front=ranking('front'), back=ranking('back'),
                runs=[dict(run=i, cutoff=c, created=t, locked=bool(owner), target=target,
                           outcome=json.loads(o) if o else None)
                      for i, c, t, owner, target, o in runs])
