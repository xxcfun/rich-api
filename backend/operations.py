"""Local task history and verified snapshots. No network or shell commands here."""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
from pathlib import Path
import sqlite3
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

ZONE = timezone(timedelta(hours=8))


def stamp():
    return datetime.now(ZONE).isoformat(timespec='seconds')


@contextmanager
def log_db(folder):
    folder.mkdir(exist_ok=True)
    with closing(sqlite3.connect(folder / 'tasks.sqlite3')) as db, db:
        db.row_factory = sqlite3.Row
        db.execute('''CREATE TABLE IF NOT EXISTS events(
            id INTEGER PRIMARY KEY, game TEXT, task TEXT, started TEXT,
            finished TEXT, state TEXT, detail TEXT)''')
        yield db


def recover(folder):
    with log_db(folder) as db:
        db.execute("UPDATE events SET state='中断', finished=?, detail='服务已重启' WHERE finished IS NULL",
                   (stamp(),))


@contextmanager
def task(folder, game, name):
    with log_db(folder) as db:
        key = db.execute('''INSERT INTO events(game,task,started,state,detail)
                         VALUES(?,?,?,'运行中','')''', (game, name, stamp())).lastrowid
    result = {}
    state = '完成'
    try:
        yield result
    except Exception as exc:
        state = '失败'
        result['detail'] = str(getattr(exc, 'detail', None) or exc)[:300]
        logging.exception('%s %s', game, name)
        raise
    finally:
        with log_db(folder) as db:
            db.execute('UPDATE events SET finished=?,state=?,detail=? WHERE id=?',
                       (stamp(), result.get('state', state), result.get('detail', ''), key))


def history(folder, game, limit):
    with log_db(folder) as db:
        return [dict(row) for row in db.execute(
            "SELECT * FROM events WHERE game IN (?, 'all') ORDER BY id DESC LIMIT ?", (game, limit))]


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def check_db(path):
    with closing(sqlite3.connect(path)) as db:
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError('数据库完整性校验失败')
        db.execute('SELECT id FROM runs LIMIT 1')
        db.execute('SELECT run FROM ledger LIMIT 1')


def verify(path):
    with ZipFile(path) as bundle, tempfile.TemporaryDirectory() as tmp:
        manifest = json.loads(bundle.read('manifest.json'))
        names = {'research.sqlite3', 'ssq.csv', 'dlt.csv', 'forward-lock.json', 'dlt-forward-lock.json'}
        if set(manifest) != names:
            raise ValueError('备份内容不完整')
        for name, expected in manifest.items():
            if checksum(bundle.read(name)) != expected:
                raise ValueError('备份校验失败 ' + name)
        restored = Path(tmp) / 'research.sqlite3'
        restored.write_bytes(bundle.read('research.sqlite3'))
        check_db(restored)


def snapshot(folder, root, label=None):
    source = folder / 'research.sqlite3'
    if not source.is_file():
        raise FileNotFoundError('研究数据库尚未初始化')
    backups = folder / 'backups'
    backups.mkdir(exist_ok=True)
    target = backups / ((label or stamp()[:10]) + '.zip')
    with tempfile.TemporaryDirectory(dir=backups) as tmp:
        db_copy = Path(tmp) / 'research.sqlite3'
        with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(db_copy)) as dst:
            src.backup(dst)
        files = [db_copy, root/'src/data/ssq.csv', root/'src/data/dlt.csv',
                 root/'docs/reports/forward-lock.json', root/'docs/reports/dlt-forward-lock.json']
        path = Path(tmp) / 'snapshot.zip'
        hashes = {}
        with ZipFile(path, 'w', compression=ZIP_DEFLATED) as bundle:
            for file in files:
                data = file.read_bytes()
                hashes[file.name] = checksum(data)
                bundle.writestr(file.name, data)
            bundle.writestr('manifest.json', json.dumps(hashes))
        verify(path)
        path.replace(target)
    return target.name


if __name__ == '__main__':
    import sys
    verify(Path(sys.argv[1]))
    print('备份文件、摘要和数据库完整性验证通过')
