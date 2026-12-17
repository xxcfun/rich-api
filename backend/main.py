"""Local draw service. Run a single worker so refreshes share one lock."""
import os
import json
from contextlib import asynccontextmanager
from threading import Event, Thread
from backend import jobs, registry, operations, center, audit, dashboard, diagnostics
import csv
import io
import logging
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from scripts import update_dlt, update_ssq

ROOT = Path(__file__).resolve().parents[1]
Game = Literal['ssq', 'dlt']
sources = {'ssq': update_ssq, 'dlt': update_dlt}
lock = Lock()
enabled = os.getenv("RISING_SYNC","1") == "1"


@asynccontextmanager
async def lifespan(app):
    stop = Event()
    app.state.stop = stop
    operations.recover(jobs.CACHE)
    if enabled:
        Thread(target=jobs.schedule, args=(stop, sync, archive), daemon=True).start()
    try:
        yield
    finally:
        stop.set()
        for signal in center.signals.values():
            signal.set()


app = FastAPI(lifespan=lifespan, title='希望你一夜暴富 · 开奖数据', version='6.1.0')
app.add_middleware(
    CORSMiddleware,
    allow_origins=['https://rich.xxcfun.cn'],
    allow_methods=['GET', 'HEAD'],
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['localhost', '127.0.0.1'])


@lru_cache(maxsize=4)
def parse(game, raw):
    source = sources[game]
    reader = csv.reader(io.StringIO(raw.decode('utf-8-sig')))
    header = update_ssq.HEADER.split(',') if game == 'ssq' else update_dlt.HEADER
    if next(reader, []) != header:
        raise ValueError('schema')
    records = {}
    for issue, *fields in reader:
        if issue in records or issue.endswith('000') or len(fields) != 8:
            raise ValueError('invalid issue')
        records[issue] = fields
    if not records or list(records) != sorted(records):
        raise ValueError('invalid order')
    source.validate(records)
    draws = []
    size = 6 if game == 'ssq' else 5
    for issue, (day, *balls) in records.items():
        values = list(map(int, balls))
        draw = dict(issue=issue, date=day, redBalls=values[:size], blueBall=values[size])
        if game == 'dlt':
            draw['blueBall2'] = values[-1]
        draws.append(draw)
    return draws


def archive(game):
    try:
        raw = sources[game].TARGET.read_bytes()
        return raw, parse(game, raw)
    except (OSError, ValueError, csv.Error, IndexError) as exc:
        logging.exception('Archive validation failed')
        raise HTTPException(503, '历史库不可用或校验失败') from exc


def summary(game):
    rows = archive(game)[1]
    return dict(game=game, total=len(rows), first=rows[0]['issue'], latest=rows[-1])


@app.get('/api/health')
def health():
    return {'status': 'ok', 'archives': [summary(game) for game in sources]}


@app.get('/api/v1/{game}/draws')
def history(game: Game, start: Optional[str] = None, end: Optional[str] = None,
            page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=500)):
    """期号范围含两端，最新一期排在最前。"""
    for issue in (start, end):
        if issue is not None and (not issue.isascii() or not issue.isdigit()
                                  or len(issue) != (7 if game == 'ssq' else 5)):
            raise HTTPException(422, '期号格式错误')
    if start and end and start > end:
        raise HTTPException(422, '起始期不能晚于截止期')
    rows = [r for r in reversed(archive(game)[1])
            if (not start or r['issue'] >= start) and (not end or r['issue'] <= end)]
    return dict(game=game, total=len(rows), page=page, size=size, items=rows[(page-1)*size:page*size])


@app.get('/api/v1/{game}/draws/{issue}')
def draw(game: Game, issue: str):
    rows = archive(game)[1]
    if issue == 'latest':
        return rows[-1]
    for row in rows:
        if row['issue'] == issue:
            return row
    raise HTTPException(404, '期号不存在')


@app.get('/api/v1/{game}/archive.csv', response_class=Response)
def download(game: Game):
    return Response(archive(game)[0], media_type='text/csv', headers={'Cache-Control': 'no-store'})


@app.post('/api/v1/{game}/refresh')
def refresh(game: Game, request: Request):
    """仅限本机同源应用。来源地址和更新程序固定，不接受外部 URL。"""
    if (request.client is None or request.client.host not in ('127.0.0.1', '::1')
            or request.headers.get('x-rising-action') != 'refresh'
            or request.headers.get('origin') not in (None, str(request.base_url).rstrip('/'))):
        raise HTTPException(403, '仅允许本机页面发起更新')
    result = sync(game)
    Thread(target=jobs.process, args=(game, archive, app.state.stop), daemon=True).start()
    return result


@app.get('/api/v1/{game}/tasks')
def tasks(game: Game, limit: int = Query(25, ge=1, le=200)):
    return operations.history(jobs.CACHE, game, limit)


@app.get('/api/v1/{game}/experiments')
def experiments(game: Game):
    data = jobs.report(game)
    return dict(enabled=enabled, nextCheck=jobs.next_check(jobs.now()).isoformat() if enabled else None,
                status=jobs.states[game].copy(), latest=summary(game)['latest']['issue'], report=data)


@app.get('/api/v1/{game}/research')
def research(game: Game, limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0)):
    return registry.research(jobs.CACHE, game, limit, offset)


@app.get('/api/v1/{game}/research/{run}')
def snapshot(game: Game, run: int):
    result = registry.get(jobs.CACHE, game, run)
    if not result:
        raise HTTPException(404, '实验版本不存在')
    return result


@app.post('/api/v1/{game}/train')
def train(game: Game, request: Request):
    if (not request.client or request.client.host not in ('127.0.0.1', '::1')
            or request.headers.get('x-rising-action') != 'train'
            or request.headers.get('origin') not in (None,str(request.base_url).rstrip('/'))):
        raise HTTPException(403, '仅允许本机页面发起训练')
    if jobs.training.locked():
        raise HTTPException(409, '已有训练任务')
    data = jobs.train(game, archive, force=True)
    Thread(target=jobs.retry, args=(app.state.stop, jobs.backup, (15,)), daemon=True).start()
    return data


@app.get('/api/v1/{game}/diagnostics')
def diagnosis(game: Game, cutoff: Optional[str] = None):
    result = diagnostics.read(game,cutoff)
    if cutoff and not result['report']:
        raise HTTPException(404, '未找到该期诊断报告')
    return dict(**result,latest=summary(game)['latest']['issue'])


@app.get('/api/v1/{game}/dashboard')
def overview(game: Game):
    return dashboard.view(game,archive,enabled)


@app.get('/api/v1/{game}/briefings/{period}')
def briefing(game: Game, period: str):
    data = dashboard.get_brief(game,period)
    if data is None:
        raise HTTPException(404, '未找到该期简报')
    return data


@app.get('/api/v1/{game}/validation')
def validation(game: Game, cutoff: Optional[str] = None):
    result = audit.read(game, cutoff)
    if cutoff and not result['report']:
        raise HTTPException(404, '未找到对应的历史复验')
    return dict(**result, latest=summary(game)['latest']['issue'])


def require_center(request):
    if (not request.client or request.client.host not in ('127.0.0.1', '::1')
            or request.headers.get('x-rising-action') != 'models'
            or request.headers.get('origin') not in (None, str(request.base_url).rstrip('/'))):
        raise HTTPException(403, '仅允许本机页面管理模型')


@app.get('/api/v1/{game}/models')
def model_status(game: Game):
    return dict(**center.status(game), latest=summary(game)['latest']['issue'])


@app.get('/api/v1/{game}/models/{key}')
def model_detail(game: Game, key: int):
    data = center.detail(game, key)
    if not data:
        raise HTTPException(404, '模型不存在')
    return data


@app.post('/api/v1/{game}/models/start', status_code=202)
def model_start(game: Game, request: Request, strategy: Literal['auto','basic']='auto'):
    require_center(request)
    try:
        center.start(game, strategy, archive, app.state.stop)
    except center.Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    return {'accepted': True}


@app.post('/api/v1/{game}/models/cancel', status_code=202)
def model_cancel(game: Game, request: Request):
    require_center(request)
    try:
        center.cancel(game)
    except center.Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    return {'accepted': True}


@app.post('/api/v1/{game}/models/{key}/activate')
def model_activate(game: Game, key: int, request: Request):
    require_center(request)
    try:
        center.activate(game, key, archive)
    except center.Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    Thread(target=jobs.retry, args=(app.state.stop, jobs.backup, (15,)), daemon=True).start()
    return {'active': key}


def sync(game):
    if not lock.acquire(blocking=False):
        raise HTTPException(409, '已有更新任务正在执行')
    try:
        with operations.task(jobs.CACHE, game, '官方同步') as event, jobs.writing:
            result = update(game)
            event['detail'] = f"截至 {result['latest']['issue']} · 新增 {result['added']} 期"
            return result
    finally:
        lock.release()


def update(game):
    state = jobs.states[game]
    try:
        state.update(sync='同步中', checked=jobs.now().isoformat())
        before = summary(game)['total']
        subprocess.run([sys.executable, str(ROOT / 'scripts' / ('update_' + game + '.py'))],
                       cwd=ROOT, timeout=180, check=True)
        result = summary(game)
        state.update(sync='已核对', added=result['total'] - before)
        return {**result, 'added': result['total'] - before}
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(504, '官方数据请求超时') from exc
    except (subprocess.CalledProcessError, OSError) as exc:
        raise HTTPException(502, '官方数据获取或校验失败，请检查服务日志') from exc
    finally:
        if state['sync']=='同步中':
            state.update(sync='同步失败',added=0)


@app.post('/api/v1/{game}/replay/{issue}')
def replay(game: Game, issue: str, request: Request):
    require_center(request)
    rows = archive(game)[1]
    index = next((i for i, row in enumerate(rows) if row['issue'] == issue), None)
    if index is None:
        raise HTTPException(404, '历史库中没有该期')
    if index < 431:
        raise HTTPException(422, '机器学习模型至少需要 431 期历史')
    if not jobs.training.acquire(blocking=False):
        raise HTTPException(409, '已有训练任务，请稍后重试')
    try:
        proc = subprocess.run([sys.executable, '-m', 'backend.replay'], cwd=ROOT,
                              env=jobs.worker_env(), timeout=600, check=True, text=True,
                              input=json.dumps([game, rows[:index]]), stdout=subprocess.PIPE)
        return dict(cutoff=rows[index-1]['issue'], predictions=json.loads(proc.stdout))
    except (subprocess.SubprocessError, ValueError) as exc:
        raise HTTPException(503, '逐期训练失败，请检查本机训练环境') from exc
    finally:
        jobs.training.release()
