import datetime as dt
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
from threading import Lock
from backend import registry, operations

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / '.runtime'
ZONE = dt.timezone(dt.timedelta(hours=8))
training = Lock()
writing = Lock()
forward_lock = Lock()
states = {g: dict(sync='等待', ml='等待') for g in ('ssq','dlt')}


def now():
    return dt.datetime.now(ZONE)


def next_check(current):
    for hour, minute in [(8, 0), (22, 0), (22, 30), (23, 30)]:
        slot = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if slot > current:
            return slot
    return (current+dt.timedelta(days=1)).replace(hour=8,minute=0,second=0,microsecond=0)


def report(game):
    return registry.get(CACHE, game)

def backup():
    with operations.task(CACHE, 'all', '自动备份') as event, writing:
        event['detail'] = operations.snapshot(CACHE, ROOT)


def forward(game):
    with operations.task(CACHE, game, 'V4 前瞻核验') as event, forward_lock:
        command = 'evaluate:forward' + (':dlt' if game == 'dlt' else '')
        result = subprocess.run(['npm', 'run', '--silent', command], cwd=ROOT, timeout=240,
                                check=True, stdout=subprocess.PIPE, text=True)
        lines = result.stdout.strip().splitlines()
        event['detail'] = ' '.join(lines[-2].split()[-3:]) + ' · ' + lines[-1]


def worker_env():
    env = dict(os.environ, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1',
               VECLIB_MAXIMUM_THREADS='1', MKL_NUM_THREADS='1')
    if sys.platform == 'darwin':
        import sysconfig
        omp = Path(sysconfig.get_path('purelib')) / 'sklearn/.dylibs'
        if (omp/'libomp.dylib').exists():
            env['DYLD_LIBRARY_PATH']=str(omp)
    return env


def train(game, archive, force=False):
    with training, operations.task(CACHE, game, '模型训练') as event:
        raw, rows = archive(game)
        sha = hashlib.sha256(raw).hexdigest()
        with operations.task(CACHE, game, 'V5 逐期核验') as check, writing:
            targets = registry.settle(CACHE, game, rows)
            check['detail'] = '已处理 ' + '、'.join(targets) if targets else '暂无新开奖待核验'
        previous = report(game)
        if not force and previous and previous['hash'] == sha and previous['version']==registry.VERSION:
            states[game]['ml']='已完成'
            event['detail'] = '数据未变，复用现有版本'
            return previous
        states[game]['ml']='训练中'
        try:
            env = worker_env()
            result = subprocess.run([sys.executable,'-m','backend.train'], env=env, cwd=ROOT,
                                    input=json.dumps([game, rows]), text=True, stdout=subprocess.PIPE,
                                    check=True, timeout=300)
            data = dict(json.loads(result.stdout), hash=sha, created=now().isoformat())
            with writing:
                if archive(game)[0] != raw:
                    raise RuntimeError('训练期间历史库发生变化，请重试')
                data = registry.save(CACHE, data)
            event['detail'] = f"版本 #{data['run']} · 预测拟合至 {rows[-1]['issue']}"
            states[game]['ml']='已完成'
            return data
        except Exception:
            states[game]['ml']='训练失败'
            raise


def retry(stop, action, delays):
    for delay in (*delays, None):
        try:
            return action()
        except Exception:
            logging.exception('任务执行失败')
            if delay is None or stop.wait(delay):
                return None


def audit_game(game, archive):
    from backend import audit
    audit.run(game, archive)


def diagnose(game, archive):
    from backend import diagnostics
    diagnostics.generate(game, archive)


def publish(game, archive):
    from backend import dashboard
    dashboard.publish(game, archive)


def process(game, archive, stop):
    # Each step can fail independently. A V4 error must not prevent a V5 registration.
    retry(stop, lambda: train(game, archive), (15, 60))
    if not stop.is_set():
        retry(stop, lambda: audit_game(game, archive), (15,))
    if not stop.is_set():
        retry(stop, lambda: diagnose(game, archive), (15,))
    if not stop.is_set():
        retry(stop, lambda: publish(game, archive), (15,))
    if not stop.is_set():
        retry(stop, backup, (15,))
    if not stop.is_set():
        retry(stop, lambda: forward(game), (15,))


def schedule(stop, sync, archive):
    while not stop.is_set():
        for game in states:
            if stop.is_set():
                return
            retry(stop, lambda: sync(game), (60, 120))
            if stop.is_set():
                return
            process(game, archive, stop)
        deadline = next_check(now())
        while not stop.is_set():
            current = now()
            if current >= deadline:
                break
            stop.wait(min(60, (deadline-current).total_seconds()))
