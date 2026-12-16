import { sha256 } from '@noble/hashes/sha2.js'
import { bytesToHex, utf8ToBytes } from '@noble/hashes/utils.js'
import {
  assertGame,
  rules,
  gameOf,
  backs,
  backHits,
  type Game,
  type Balls,
  disputedDates,
  numbers,
  quality,
  type Draw,
} from '../domain'

import { models, defaults, propose, validate, isModel, type Model, type Options } from './models'
export const version = '3.0.0'
const baselineVersion = '2.0.0'
export const rngVersion = 'sha256-counter-be-v1'
export interface Config {
  game?: Game
  start: string
  end: string
  window: number
  mode: 'rolling' | 'expanding'
  strategy: 'M01' | 'F00' | 'L01' | Model
  options?: Options
  count: number
  repeats: number
  seed: string
  split: '开发' | '验证' | '最终测试'
}
export type Ticket = Balls
export const strategies = { M01: '历史频率', ...models, L01: '上期号码', F00: '固定样例（验算）' }
export function digest(value: unknown) {
  return bytesToHex(sha256(utf8ToBytes(JSON.stringify(value))))
}
export function snapshot(rows: Draw[]) {
  return digest(rows.map((d) => [d.issue, d.date, ...d.redBalls, ...backs(d)]))
}
// Independent streams for each issue and repeat. No data or snapshot hash in seed.
export function randomIndex(seed: string, issue: string, repeat: number) {
  const initial = sha256(utf8ToBytes(JSON.stringify([seed, 'B00', baselineVersion, issue, repeat])))
  let block = new DataView(initial.buffer, initial.byteOffset, 32)
  let pos = 0,
    counter = 0
  return (size: number) => {
    const limit = 2 ** 32 - (2 ** 32 % size)
    for (;;) {
      if (pos === 32) {
        const input = new Uint8Array(36)
        input.set(initial)
        new DataView(input.buffer).setUint32(32, ++counter)
        const next = sha256(input)
        block = new DataView(next.buffer, next.byteOffset, 32)
        pos = 0
      }
      const n = block.getUint32(pos)
      pos += 4
      if (n < limit) return n % size
    }
  }
}
export function baseline(
  seed: string,
  issue: string,
  repeat: number,
  count: number,
  game: Game = 'ssq',
) {
  const rule = rules[game]
  const pick = randomIndex(seed, issue, repeat)
  const result: Ticket[] = [],
    seen = new Set<string>()
  while (result.length < count) {
    const pool = numbers(rule.size)
    for (let i = 0; i < rule.count; i++) {
      const j = i + pick(rule.size - i)
      const value = pool[i]
      pool[i] = pool[j]
      pool[j] = value
    }
    const redBalls = pool.slice(0, rule.count).sort((a, b) => a - b),
      first = pick(rule.backSize) + 1
    const ticket: Ticket = { redBalls, blueBall: first }
    if (game === 'dlt') {
      const index = pick(rule.backSize - 1) + 1
      const second = index >= first ? index + 1 : index
      ticket.blueBall = Math.min(first, second)
      ticket.blueBall2 = Math.max(first, second)
    }
    const key = redBalls.join(',') + '+' + backs(ticket).join(',')
    if (seen.has(key)) continue
    seen.add(key)
    result.push(ticket)
  }
  return result
}
export function generate(
  history: Draw[],
  strategy: Config['strategy'],
  count: number,
  config?: Config,
): Ticket[] {
  const game = config?.game ?? 'ssq',
    r = rules[game]
  if (isModel(strategy))
    return propose(
      history,
      {
        strategy,
        game,
        count,
        seed: config?.seed ?? 'ssq-2026',
        window: config?.window ?? history.length,
        options: config?.options ?? defaults(game),
      },
      false,
    ).top
  if (strategy === 'F00' && game === 'dlt')
    return [{ redBalls: [1, 2, 3, 4, 5], blueBall: 3, blueBall2: 4 }]
  if (strategy === 'F00') return [{ redBalls: [1, 2, 3, 4, 5, 6], blueBall: 3 }]
  if (strategy === 'L01') {
    const d = history.at(-1)!
    return [
      {
        redBalls: [...d.redBalls],
        blueBall: d.blueBall,
        ...(d.blueBall2 ? { blueBall2: d.blueBall2 } : {}),
      },
    ]
  }
  const red = new Uint32Array(r.size + 1),
    blue = new Uint32Array(r.backSize + 1)
  for (const d of history) {
    for (const n of d.redBalls) red[n]++
    for (const n of backs(d)) blue[n]++
  }
  const rank = (t: Uint32Array) => numbers(t.length - 1).sort((a, b) => t[b] - t[a] || a - b)
  const reds = rank(red),
    blues = rank(blue)
  // Balanced blocks: take consecutive groups in frequency order, wrapping once needed.
  return Array.from({ length: count }, (_, i) => ({
    redBalls: Array.from({ length: r.count }, (_, j) => reds[(r.count * i + j) % r.size]).sort(
      (a, b) => a - b,
    ),
    ...(game === 'ssq'
      ? { blueBall: blues[i % 16] }
      : {
          blueBall: Math.min(blues[(2 * i) % 12], blues[(2 * i + 1) % 12]),
          blueBall2: Math.max(blues[(2 * i) % 12], blues[(2 * i + 1) % 12]),
        }),
  }))
}
export function preflight(rows: Draw[], c: Config) {
  assertGame(rows, c.game ?? 'ssq')
  const from = rows.findIndex((d) => d.issue === c.start),
    to = rows.findIndex((d) => d.issue === c.end)
  if (from < 0 || to < from) throw Error('目标期号不存在或顺序错误')
  if (!Number.isInteger(c.window) || c.window < 1 || from < c.window)
    throw Error('目标起始期之前没有足够的训练记录')
  if (
    !['rolling', 'expanding'].includes(c.mode) ||
    !Object.hasOwn(strategies, c.strategy) ||
    !['开发', '验证', '最终测试'].includes(c.split)
  )
    throw Error('未知策略、窗口或分区')
  if (
    !Number.isInteger(c.count) ||
    c.count < 1 ||
    c.count > 16 ||
    (['F00', 'L01'].includes(c.strategy) && c.count !== 1)
  )
    throw Error('模型支持 1–16 注，固定样例与上期号码仅支持单注')
  if (!Number.isInteger(c.repeats) || c.repeats < 1 || !c.seed.trim() || c.seed.length > 80)
    throw Error('请输入正整数重复次数和有效种子')
  if (isModel(c.strategy))
    validate({ ...c, strategy: c.strategy, options: c.options ?? defaults(c.game) })
  const total = to - from + 1
  if (c.repeats > 10000 || total * c.repeats * c.count > 10000000)
    throw Error('单次最多 10,000 轮、1,000 万注对照，请缩小区间或注数')
  const slice = rows.slice(from - c.window, to + 1)
  const { gaps, dates } = quality(slice)
  if (gaps.length || dates.length) throw Error(gaps[0] || dates[0])
  return {
    from,
    to,
    total,
    uncertain: slice.filter((d) => disputedDates.includes(d.issue)).map((d) => d.issue),
  }
}
function evaluate(d: Draw, t: Ticket) {
  return {
    red: t.redBalls.filter((n) => d.redBalls.includes(n)).length,
    blue: backHits(d, t),
  }
}
function totals(game: Game = 'ssq') {
  const r = rules[game]
  return {
    red: 0,
    blue: 0,
    best: 0,
    joint: Array.from({ length: r.count + 1 }, () => Array<number>(r.backCount + 1).fill(0)),
  }
}
function normalize(t: ReturnType<typeof totals>, periods: number, k: number) {
  const n = periods * k
  return { red: t.red / n, blue: t.blue / n, best: t.best / periods, joint: t.joint, tickets: n }
}
export function simulate(rows: Draw[], c: Config, progress?: (done: number, total: number) => void) {
  const { from, to, total, uncertain } = preflight(rows, c)
  const rule = rules[c.game ?? 'ssq']
  const model = totals(c.game),
    random = totals(c.game),
    rounds = new Float64Array(c.repeats)
  const details = []
  for (let i = from; i <= to; i++) {
    const start = (c.mode === 'rolling' ? i : from) - c.window
    const history = rows.slice(start, i)
    let candidates: Ticket[]
    try {
      candidates = generate(history, c.strategy, c.count, c)
    } catch (e) {
      throw Error(rows[i].issue + ' 期 · ' + (e as Error).message)
    }
    const keys = new Set<string>()
    for (const t of candidates) {
      if (
        t.redBalls.length !== rule.count ||
        t.redBalls.some(
          (v, j) => !Number.isInteger(v) || v < 1 || v > rule.size || (j > 0 && v <= t.redBalls[j - 1]),
        ) ||
        gameOf(t) !== (c.game ?? 'ssq') ||
        backs(t).some(
          (v, i) => !Number.isInteger(v) || v < 1 || v > rule.backSize || (i > 0 && v <= t.blueBall),
        )
      )
        throw Error('策略返回非法号码')
      keys.add(JSON.stringify(t))
    }
    if (keys.size !== c.count || candidates.length !== c.count) throw Error('候选不足或重复')
    const actual = rows[i]
    const tickets = candidates.map((t) => {
      const hit = evaluate(actual, t)
      model.red += hit.red
      model.blue += hit.blue
      model.joint[hit.red][hit.blue]++
      return { ...t, ...hit }
    })
    model.best += Math.max(...tickets.map((t) => t.red))
    let red = 0,
      blue = 0
    for (let r = 0; r < c.repeats; r++) {
      let best = 0
      for (const ticket of baseline(c.seed, actual.issue, r, c.count, c.game)) {
        const hit = evaluate(actual, ticket)
        red += hit.red
        blue += hit.blue
        rounds[r] += hit.red
        random.joint[hit.red][hit.blue]++
        best = Math.max(best, hit.red)
      }
      random.best += best
    }
    random.red += red
    random.blue += blue
    details.push({
      start: history[0].issue,
      end: history.at(-1)!.issue,
      actual,
      tickets,
      randomRed: red / (c.repeats * c.count),
      randomBlue: blue / (c.repeats * c.count),
    })
    if ((i - from) % 5 === 0 || i === to) progress?.(i - from + 1, total)
  }
  const strategy = normalize(model, total, c.count),
    control = normalize(random, total * c.repeats, c.count)
  const values = rounds.map((n) => n / (total * c.count)).sort()
  const quantile = (q: number) => values[Math.ceil(q * c.repeats) - 1]
  const se =
    c.repeats === 1
      ? null
      : Math.sqrt(
          values.reduce((sum, x) => sum + (x - control.red) ** 2, 0) / (c.repeats - 1) / c.repeats,
        )
  return {
    strategy,
    control,
    total,
    uncertain,
    details,
    delta: strategy.red - control.red,
    low: quantile(0.025),
    high: quantile(0.975),
    se,
  }
}
export type Result = ReturnType<typeof simulate>
export function exportCsv(c: Config, result: Result) {
  const lines = [
    c.game === 'dlt'
      ? 'issue,strategy,repeat,ticket,trainStart,trainEnd,date,frontBalls,backBalls,actualFront,actualBack,frontHits,backHits'
      : 'issue,strategy,repeat,ticket,trainStart,trainEnd,date,redBalls,blueBall,actualRed,actualBlue,redHits,blueHit',
  ]
  for (const d of result.details)
    d.tickets.forEach((t, i) =>
      lines.push(
        [
          d.actual.issue,
          c.strategy,
          1,
          i + 1,
          d.start,
          d.end,
          d.actual.date,
          t.redBalls.join(' '),
          backs(t).join(' '),
          d.actual.redBalls.join(' '),
          backs(d.actual).join(' '),
          t.red,
          t.blue,
        ].join(','),
      ),
    )
  return lines.join('\r\n')
}
