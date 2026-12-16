import {
  digest,
  generate,
  simulate,
  snapshot,
  version,
  rngVersion,
  type Result,
  type Config,
} from './backtest'
import { defaults, models, validate, isModel, type Model, type Options } from './models'
import { holm } from './diagnostics'
import { assertGame, backHits, rules, type Game, quality, type Draw } from '../domain'

export const protocol = 'walk-forward-v1'
export const methods = { M01: '历史频率', ...models }
type Method = Model | 'M01'
export interface Grid {
  game?: Game
  methods: Method[]
  windows: number[]
  shorts: number[]
  folds: number
  size: number
  horizon: number
  repeats: number
  seed: string
  mode: 'history' | 'future'
}
export const standard = (game: Game = 'ssq'): Grid => ({
  ...(game === 'dlt' ? { game } : {}),
  methods: Object.keys(methods) as Method[],
  windows: [30, 60, 100],
  shorts: [5],
  folds: 4,
  size: 100,
  horizon: 200,
  repeats: 1000,
  seed: game + '-2026',
  mode: 'history',
})
interface Candidate {
  strategy: Method
  window: number
  options: Options
}
type Progress = (done: number, total: number) => void
function positive(n: number) {
  return Number.isSafeInteger(n) && n > 0
}
function unique<T>(arr: T[]) {
  return arr.length > 0 && new Set(arr).size === arr.length
}
export function gridCandidates(g: Grid) {
  if (!unique(g.methods) || !unique(g.windows) || !unique(g.shorts))
    throw Error('模型、训练窗和短窗均不能为空或重复')
  if (
    !g.methods.every((m) => Object.hasOwn(methods, m)) ||
    !g.windows.every(positive) ||
    !g.shorts.every((n) => positive(n) && n >= 2)
  )
    throw Error('请检查模型与窗口，短窗至少 2 期')
  if (
    ![g.folds, g.size, g.horizon, g.repeats].every(positive) ||
    g.folds < 2 ||
    g.folds > 12 ||
    g.horizon > 2000 ||
    g.folds * g.size > 5000 ||
    g.repeats > 10000 ||
    g.repeats * g.horizon > 10000000
  )
    throw Error('请使用 2–12 段、合计最多 5000 期验证、1–2000 期测试及最多 10000 轮、1000 万注对照')
  if (!['history', 'future'].includes(g.mode) || !g.seed.trim() || g.seed.length > 80)
    throw Error('请检查实验模式和种子')
  const candidates: Candidate[] = []
  for (const strategy of g.methods)
    for (const window of g.windows) {
      const variants = ['M03', 'M04', 'M07', 'M08'].includes(strategy) ? g.shorts : [5]
      for (const short of variants) {
        const options = { ...defaults(g.game), short }
        if (isModel(strategy))
          validate({ game: g.game, strategy, window, options, count: 1, seed: g.seed })
        candidates.push({ strategy, window, options })
        if (candidates.length > 96) throw Error('每批最多 96 组配置，请精简参数范围')
      }
    }
  return candidates
}
export function boundaries(n: number, g: Grid) {
  const candidates = gridCandidates(g)
  const cut = n - (g.mode === 'history' ? g.horizon : 0)
  const first = cut - g.folds * g.size
  const min = Math.max(...g.windows)
  if (first < min) throw Error('数据不足，至少需要 ' + (min + n - first) + ' 期')
  return { cut, first, min, candidates }
}

// One ticket per issue. Under independent uniform draws the conditional hit law
// is identical for any selection measurable from strictly earlier records.
function choose(n: number, k: number) {
  let v = 1
  for (let i = 1; i <= k; i++) v = (v * (n - i + 1)) / i
  return v
}
export const expectation = (game: Game = 'ssq') => rules[game].count ** 2 / rules[game].size
export const fairMean = expectation()
export function nullLaw(periods: number, game: Game = 'ssq') {
  const { count: kMax, size } = rules[game]
  const one = Array.from(
    { length: kMax + 1 },
    (_, j) => (choose(kMax, j) * choose(size - kMax, kMax - j)) / choose(size, kMax),
  )
  const mass = new Float64Array(kMax * periods + 1)
  mass[0] = 1
  for (let i = 0; i < periods; i++) {
    for (let j = i * kMax; j >= 0; j--) {
      const weight = mass[j]
      if (!weight) continue
      mass[j] = weight * one[0]
      for (let k = 1; k <= kMax; k++) mass[j + k] += weight * one[k]
    }
  }
  const tail = new Float64Array(mass.length)
  let sum = 0
  for (let i = mass.length - 1; i >= 0; i--) {
    sum += mass[i]
    tail[i] = Math.min(1, sum)
  }
  const quantile = (p: number) =>
    mass.findIndex((_, i) => i === mass.length - 1 || tail[i + 1] <= 1 - p) / periods
  return { tail, low: quantile(0.025), high: quantile(0.975) }
}
function checkSequence(rows: Draw[]) {
  const { gaps, dates } = quality(rows)
  if (gaps.length || dates.length) throw Error(gaps[0] || dates[0])
  for (let i = 1; i < rows.length; i++)
    if (rows[i].issue <= rows[i - 1].issue) throw Error('期号必须严格升序')
}
function score(rows: Draw[], start: number, end: number, model: Candidate, grid: Grid) {
  let red = 0,
    blue = 0
  for (let i = start; i < end; i++) {
    const history = rows.slice(i - model.window, i)
    const config: Config = {
      ...model,
      count: 1,
      game: grid.game,
      seed: grid.seed,
      start: history[0].issue,
      end: history.at(-1)!.issue,
      repeats: 1,
      mode: 'rolling',
      split: '验证',
    }
    try {
      const [t] = generate(history, model.strategy, 1, config)
      red += t.redBalls.filter((v) => rows[i].redBalls.includes(v)).length
      blue += backHits(rows[i], t)
    } catch (e) {
      throw Error(model.strategy + ' · ' + rows[i].issue + ' 期失败，整批中止。' + (e as Error).message)
    }
  }
  return { start: rows[start].issue, end: rows[end - 1].issue, red, blue, mean: red / (end - start) }
}
// Callers send the search worker only the prefix. No test rows, labels or digest enter selection.
export function select(prefix: Draw[], grid: Grid, progress?: Progress) {
  const g = structuredClone(grid)
  const n = prefix.length
  const { first, candidates, min } = boundaries(n + (g.mode === 'history' ? g.horizon : 0), g)
  assertGame(prefix, g.game ?? 'ssq')
  checkSequence(prefix.slice(first - min))
  const periods = g.folds * g.size
  const law = nullLaw(periods, g.game)
  let step = 0
  const ranking = candidates.map((candidate) => {
    const folds = Array.from({ length: g.folds }, (_, k) => {
      const start = first + k * g.size
      const band = score(prefix, start, start + g.size, candidate, g)
      progress?.(++step, candidates.length * g.folds)
      return band
    })
    const red = folds.reduce((s, f) => s + f.red, 0)
    const blue = folds.reduce((s, f) => s + f.blue, 0)
    const mean = red / periods
    const sd = Math.sqrt(folds.reduce((s, f) => s + (f.mean - mean) ** 2, 0) / (g.folds - 1))
    return {
      candidate,
      folds,
      mean,
      sd,
      blue: blue / periods,
      worst: Math.min(...folds.map((f) => f.mean)),
      raw: law.tail[red],
      adjusted: 1,
    }
  })
  const adjusted = holm(ranking.map((a) => a.raw))
  ranking.forEach((a, i) => (a.adjusted = adjusted[i]))
  ranking.sort(
    (a, b) =>
      b.mean - a.mean ||
      b.worst - a.worst ||
      a.candidate.strategy.localeCompare(b.candidate.strategy, 'en') ||
      a.candidate.window - b.candidate.window ||
      a.candidate.options.short - b.candidate.options.short,
  )
  const body = {
    protocol,
    engine: version,
    rng: rngVersion,
    grid: g,
    ranking,
    cut: n,
    cutoff: prefix[n - 1].issue,
    prefixHash: snapshot(prefix),
    winner: ranking[0].candidate,
  }
  return { ...body, seal: digest(body) }
}
export type Selection = ReturnType<typeof select>
export interface Lock {
  selection: Selection
  registered: string
  datasetId: string
  datasetName: string
  id: string
}
export function shanghaiDay(iso: string) {
  return new Date(Date.parse(iso) + 8 * 3600000).toISOString().slice(0, 10)
}
export function lock(
  selection: Selection,
  datasetId: string,
  datasetName: string,
  registered: string,
): Lock {
  const body = { selection, registered, datasetId, datasetName }
  return { ...body, id: digest(body) }
}
export function inspect(plan: Lock, rows: Draw[]) {
  const { id, ...body } = plan
  const { seal, ...s } = plan.selection
  if (
    digest(body) !== id ||
    digest(s) !== seal ||
    s.engine !== version ||
    s.protocol !== protocol ||
    s.rng !== rngVersion ||
    digest(s.winner) !== digest(s.ranking[0].candidate)
  )
    throw Error('协议、版本或锁定参数校验失败')
  assertGame(rows.slice(0, s.cut), s.grid.game ?? 'ssq')
  if (snapshot(rows.slice(0, s.cut)) !== s.prefixHash)
    throw Error('原始训练历史已更改，不能用新数据替换已锁定的快照')
  let start = s.cut
  if (s.grid.mode === 'future') {
    const day = shanghaiDay(plan.registered)
    if (rows[start - 1].date > day) throw Error('数据中存在登记日后的记录')
    while (start < rows.length && rows[start].date <= day) start++
  }
  const end = start + s.grid.horizon
  assertGame(rows.slice(s.cut, end), s.grid.game ?? 'ssq')
  checkSequence(rows.slice(s.cut - 1, end))
  return { start, end, collected: Math.min(rows.length, end) - start, ready: rows.length >= end }
}
export function evaluate(plan: Lock, rows: Draw[], progress?: Progress) {
  const { start, end, ready } = inspect(plan, rows)
  if (!ready) throw Error('测试样本尚未收齐，禁止提前查看分数')
  const { winner, grid } = plan.selection
  const config: Config = {
    ...winner,
    ...(grid.game ? { game: grid.game } : {}),
    mode: 'rolling',
    count: 1,
    start: rows[start].issue,
    end: rows[end - 1].issue,
    seed: grid.seed,
    repeats: grid.repeats,
    split: '最终测试',
  }
  const result = simulate(rows.slice(0, end), config, progress)
  const law = nullLaw(grid.horizon, grid.game)
  const hits = result.details.reduce((sum, v) => sum + v.tickets[0].red, 0)
  return {
    result,
    config,
    hash: snapshot(rows.slice(0, end)),
    skipped: start - plan.selection.cut,
    low: law.low,
    high: law.high,
    p: law.tail[hits],
    effect: result.strategy.red - expectation(grid.game),
  }
}
export type Outcome = ReturnType<typeof evaluate>
export function auditCsv(plan: Lock, r: Result) {
  return [
    plan.selection.grid.game === 'dlt'
      ? 'issue,model,window,train_start,train_end,front,back,random_front,random_back'
      : 'issue,model,window,train_start,train_end,red,blue,random_red,random_blue',
    ...r.details.map((d) =>
      [
        d.actual.issue,
        plan.selection.winner.strategy,
        plan.selection.winner.window,
        d.start,
        d.end,
        d.tickets[0].red,
        d.tickets[0].blue,
        d.randomRed,
        d.randomBlue,
      ].join(','),
    ),
  ].join('\r\n')
}
