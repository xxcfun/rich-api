"""Isolated model library. No writes to the forward ledger or existing research runs."""
from contextlib import contextmanager
import hmac
import json
import logging
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from threading import Event, Lock, Thread
import time

from backend import jobs, operations, registry

guard = Lock()
states = {g: dict(status='空闲', percent=0, label='') for g in jobs.states}
signals = {g: Event() for g in states}


class Conflict(Exception):
    pass


@contextmanager
def library():
    with registry.database(jobs.CACHE) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS artifacts(
            id INTEGER PRIMARY KEY, game TEXT NOT NULL, created TEXT, cutoff TEXT,
            meta TEXT, binary BLOB, signature TEXT)''')
        db.execute('''CREATE TABLE IF NOT EXISTS active_model(
            game TEXT PRIMARY KEY, artifact INTEGER, output TEXT)''')
        yield db


def signature(game, meta, binary, create=False):
    key = jobs.CACHE / 'model.key'
    if create and not key.exists():
        with key.open('xb') as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(secrets.token_bytes(32))
    if not key.exists():
        raise Conflict('缺少本机模型密钥')
    mac = hmac.new(key.read_bytes(), digestmod='sha256')
    mac.update(game.encode()+meta.encode())
    mac.update(binary)
    return mac.hexdigest()


def store(meta, binary):
    game = meta['game']
    meta.update(created=operations.stamp(), size=len(binary), sha256=operations.checksum(binary))
    data = json.dumps(meta, allow_nan=False)
    with library() as db:
        mac = signature(game, data, binary, create=True)
        key = db.execute('''INSERT INTO artifacts(game,created,cutoff,meta,binary,signature)
                         VALUES(?,?,?,?,?,?)''', (game, meta['created'], meta['test'][1],
                                                  data, binary, mac)).lastrowid
        db.execute('INSERT OR IGNORE INTO active_model VALUES(?,?,?)',
                   (game, key, json.dumps(meta['output'])))
        return key


def detail(game, key):
    with library() as db:
        row = db.execute('SELECT meta FROM artifacts WHERE game=? AND id=?', (game, key)).fetchone()
    return dict(json.loads(row[0]), id=key) if row else None


def read_model(game, key):
    with library() as db:
        row = db.execute('SELECT meta,binary,signature FROM artifacts WHERE game=? AND id=?',
                         (game, key)).fetchone()
    if not row:
        raise Conflict('模型不存在')
    data, binary, mac = row
    if not hmac.compare_digest(signature(game, data, binary), mac):
        raise Conflict('模型签名校验失败')
    return json.loads(data), binary


def status(game):
    with library() as db:
        active = db.execute('SELECT artifact,output FROM active_model WHERE game=?', (game,)).fetchone()
        versions = db.execute('SELECT id,cutoff,created FROM artifacts WHERE game=? ORDER BY id DESC',
                              (game,)).fetchall()
    with guard:
        return dict(task=states[game].copy(), busy=jobs.training.locked(),
                    active=active[0] if active else None, output=json.loads(active[1]) if active else None,
                    versions=[dict(id=i, cutoff=c, created=t) for i, c, t in versions])


def worker(folder, config, signal=None):
    (folder/'input.json').write_text(json.dumps(config))
    env = dict(jobs.worker_env(), PYTHONPATH=str(jobs.ROOT))
    progress = folder/'progress.json'
    deadline = time.monotonic()+900
    with subprocess.Popen([sys.executable, '-m', 'backend.tuning'], cwd=folder, env=env) as proc:
        try:
            while proc.poll() is None:
                if signal and signal.is_set():
                    return None
                if time.monotonic() > deadline:
                    raise TimeoutError('训练超时')
                if progress.exists():
                    with guard:
                        states[config['game']].update(json.loads(progress.read_text()))
                time.sleep(.25)
            if proc.returncode:
                raise Conflict('模型进程失败，请核对依赖版本和服务日志')
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
    return json.loads((folder/'result.json').read_text())


def build(game, strategy, archive, stop):
    state, signal = states[game], signals[game]
    try:
        with operations.task(jobs.CACHE, game, '模型寻优') as event, \
                tempfile.TemporaryDirectory(dir=jobs.CACHE) as tmp:
            raw, rows = archive(game)
            folder = Path(tmp)
            meta = worker(folder, dict(action='build', game=game, strategy=strategy, rows=rows), signal)
            with guard:
                if signal.is_set() or meta is None:
                    state.update(status='已取消', label='未保存模型')
                    event.update(detail='已取消，未保存模型', state='已取消')
                    return
                state.update(status='保存中', label='校验数据版本', percent=99)
            with jobs.writing:
                if archive(game)[0] != raw:
                    raise Conflict('训练期间开奖数据已变更，请重新训练')
                meta['hash'] = operations.checksum(raw)
                key = store(meta, (folder/'models.joblib').read_bytes())
            event['detail'] = f'模型 #{key} · {rows[-1]["issue"]}'
            with guard:
                state.update(status='已完成', percent=100, label=event['detail'])
    except Exception as exc:
        logging.exception('训练中心失败')
        with guard:
            state.update(status='失败', label=str(exc)[:200])
        return
    finally:
        jobs.training.release()
    jobs.retry(stop, jobs.backup, (15,))


def start(game, strategy, archive, stop):
    if not jobs.training.acquire(blocking=False):
        raise Conflict('已有训练任务正在运行')
    try:
        with guard:
            signals[game].clear()
            states[game] = dict(status='训练中', label='准备数据', percent=0)
        Thread(target=build, args=(game, strategy, archive, stop), daemon=False).start()
    except Exception:
        with guard:
            states[game].update(status='失败', label='未能创建训练任务')
        jobs.training.release()
        raise


def cancel(game):
    with guard:
        if states[game]['status'] != '训练中':
            raise Conflict('当前没有可取消的训练')
        states[game].update(status='取消中', label='正在停止进程')
        signals[game].set()


def activate(game, key, archive):
    if not jobs.training.acquire(blocking=False):
        raise Conflict('已有训练任务正在运行')
    try:
        with operations.task(jobs.CACHE, game, '模型载入') as event:
            meta, binary = read_model(game, key)
            raw, rows = archive(game)
            if rows[-1]['issue'] < meta['test'][1]:
                raise Conflict('历史库早于训练截止期')
            prefix = b''.join(raw.splitlines(keepends=True)[:meta['count']+1])
            if operations.checksum(prefix) != meta['hash']:
                raise Conflict('历史档案和训练快照冲突，请核对开奖数据')
            with tempfile.TemporaryDirectory(dir=jobs.CACHE) as tmp:
                folder = Path(tmp)
                (folder/'models.joblib').write_bytes(binary)
                output = worker(folder, dict(action='load', game=game, rows=rows[-200:],
                                packages=meta['environment']['packages'], featureHash=meta['featureHash']))
            if meta['hash'] == operations.checksum(raw) and output != meta['output']:
                raise Conflict('同一历史数据复算结果不一致')
            with jobs.writing, library() as db:
                if archive(game)[0] != raw:
                    raise Conflict('复算期间开奖数据已变更')
                db.execute('INSERT OR REPLACE INTO active_model VALUES(?,?,?)',
                           (game, key, json.dumps(output)))
            event['detail'] = f"模型 #{key} · 复算至 {output['cutoff']}"
    finally:
        jobs.training.release()
