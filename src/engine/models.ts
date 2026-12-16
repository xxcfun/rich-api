import {
  assertGame,
  rules,
  gameOf,
  backs,
  type Game,
  type Balls,
  numbers,
  quality,
  type Draw,
} from '../domain'
import { sha256 } from '@noble/hashes/sha2.js'
import { bytesToHex, utf8ToBytes } from '@noble/hashes/utils.js'

export const models = {
  M02: '遗漏百分位',
  M03: '多周期排名',
  M04: '指数移动平均',
  M05: '红球共现',
  M06: '状态转移',
  M07: '贝叶斯更新',
  M08: '多模型融合',
}
export type Model = keyof typeof models
export const explanations = {
  M02: '按当前遗漏在完整间隔中的百分位排名。缺少完整间隔的号码取中性分 50。',
  M03: '对训练期末段的短窗、中窗与完整训练窗分别排名，以 5∶3∶2 合并。',
  M04: '用短窗均值初始化，再以 2 / (短窗 + 1) 为更新系数逐期计算。',
  M05: '将 15 对红球的平均共现频率加入组合评分。单号部分按历史频率排名。',
  M06: '取末期是否出现为当前状态，统计对应状态的下一期命中比率，以理论频率平滑。',
  M07: '早期样本更新理论先验，再折半保留早期证据，使用最近短窗的全部记录更新。',
  M08: '将六项单号排名按权重归一化后融合。红球共现作为额外的组合分项。',
}
export const factors = ['M01', 'M02', 'M03', 'M04', 'M06', 'M07'] as const
export const factorNames = { ...models, M01: '历史频率' }
export type Factor = (typeof factors)[number]
export function describe(text: string, game: Game) {
  return game === 'dlt'
    ? text.replaceAll('红球', '前区').replaceAll('蓝球', '后区').replace('15 对', '10 对')
    : text
}
export function defaults(game: Game = 'ssq') {
  const r = rules[game]
  return {
    short: 5,
    middle: 15,
    reverse: false,
    weights: { M01: 1, M02: 1, M03: 1, M04: 1, M06: 1, M07: 1 },
    pair: 1,
    min: r.min as number,
    max: r.max as number,
    spanMin: r.count - 1,
    spanMax: r.size - 1,
    odd: -1,
    zones: '',
    include: '',
    exclude: '',
    blues: '',
  }
}
export type Options = ReturnType<typeof defaults>
export interface Spec {
  game?: Game
  strategy: Model
  options: Options
  count: number
  window: number
  seed: string
}
export function isModel(s: string): s is Model {
  return Object.hasOwn(models, s)
}
export function list(text: string, max: number) {
  if (!text.trim()) return []
  const parts = text.trim().split(/[\s,，、]+/)
  const values = parts.map(Number)
  if (
    parts.some((p) => !/^\d{1,2}$/.test(p)) ||
    values.some((v) => v < 1 || v > max) ||
    new Set(values).size !== values.length
  )
    throw Error('请输入 1–' + max + ' 的不重复号码，用空格分隔')
  return values
}
export function validate(spec: Spec) {
  const r = rules[spec.game ?? 'ssq']
  const { strategy, window, options: o, count, seed } = spec
  if (
    !isModel(strategy) ||
    !Number.isInteger(window) ||
    window < 2 ||
    !Number.isInteger(count) ||
    count < 1 ||
    count > 16 ||
    !seed.trim() ||
    seed.length > 80
  )
    throw Error('至少训练 2 期，生成 1–16 注，并提供有效种子')
  if (
    Object.keys(o).sort().join() !== Object.keys(defaults()).sort().join() ||
    Object.keys(o.weights).sort().join() !== factors.join() ||
    typeof o.reverse !== 'boolean'
  )
    throw Error('参数字段不匹配')
  const weight = Object.values(o.weights)
  if (
    [...weight, o.pair].some((n) => !Number.isFinite(n) || n < 0 || n > 100) ||
    (strategy === 'M08' && !weight.some(Boolean)) ||
    (strategy === 'M05' && !o.pair)
  )
    throw Error('权重须为 0–100，启用的模型必须有正权重')
  if (
    !Number.isInteger(o.short) ||
    o.short < 2 ||
    !Number.isInteger(o.middle) ||
    ((strategy === 'M03' || (strategy === 'M08' && o.weights.M03 > 0)) && o.middle <= o.short)
  )
    throw Error('短窗至少 2 期，中窗须大于短窗')
  const uses = (key: Factor) => strategy === key || (strategy === 'M08' && o.weights[key] > 0)
  if ((uses('M03') && o.middle >= window) || ((uses('M04') || uses('M07')) && o.short >= window))
    throw Error('训练期数必须大于启用的短窗和中窗')
  if (
    ![o.min, o.max, o.spanMin, o.spanMax, o.odd].every(Number.isInteger) ||
    o.min < r.min ||
    o.max > r.max ||
    o.min > o.max ||
    o.spanMin < r.count - 1 ||
    o.spanMax > r.size - 1 ||
    o.spanMin > o.spanMax ||
    o.odd < -1 ||
    o.odd > r.count
  )
    throw Error('请检查和值、跨度与奇数数量范围')
  const include = list(o.include, r.size),
    exclude = list(o.exclude, r.size),
    blues = list(o.blues, r.backSize)
  if (blues.length && blues.length < r.backCount) throw Error('可用后区号码至少需要 2 个')
  if (
    include.length > r.count ||
    exclude.length > r.size - r.count ||
    include.some((v) => exclude.includes(v))
  )
    throw Error(r.front + '必含与排除冲突或数量不可行')
  const zones = o.zones.trim()
    ? o.zones
        .trim()
        .split(/[ :：,，]+/)
        .map(Number)
    : []
  if (
    zones.length &&
    (zones.length !== 3 ||
      !zones.every((n) => Number.isInteger(n) && n >= 0) ||
      zones.reduce((a, b) => a + b) !== r.count)
  )
    throw Error('三区数量须为三个非负整数且合计为 ' + r.count)
  return { include, exclude, blues, zones, uses }
}
// Equal observations receive the average of their ranks; unavailable scores stay neutral.
export function ranks(raw: (number | null)[], ascending = false) {
  const valid = raw.filter((v): v is number => v !== null)
  return raw.map((v) => {
    if (v === null || valid.length < 2) return 50
    let below = 0,
      equal = 0
    for (const x of valid) {
      if (v === x) equal++
      else if (ascending ? x > v : x < v) below++
    }
    return (100 * (below + (equal - 1) / 2)) / (valid.length - 1)
  })
}
function singles(rows: Draw[], red: boolean, spec: Spec) {
  const r = rules[spec.game ?? 'ssq'],
    o = spec.options,
    n = rows.length,
    p = red ? r.count / r.size : r.backCount / r.backSize,
    ids = numbers(red ? r.size : r.backSize)
  const k = Math.min(o.short, n),
    m = Math.min(o.middle, n)
  const raw = ids.map((id) => {
    let last = -1,
      short = 0,
      mid = 0,
      c = 0,
      ema = 0,
      transitions = 0,
      success = 0,
      prev = false
    const gaps: number[] = []
    const hit = (d: Draw) => (red ? d.redBalls.includes(id) : d.blueBall === id || d.blueBall2 === id)
    const state = hit(rows[n - 1])
    for (let i = 0; i < n; i++) {
      const x = hit(rows[i])
      if (i && prev === state) {
        transitions++
        success += +x
      }
      prev = x
      if (x) {
        if (last >= 0) gaps.push(i - last - 1)
        last = i
        c++
        if (i >= n - k) short++
        if (i >= n - m) mid++
      }
      if (i === k - 1) ema = c / k
      else if (i >= k) ema += (2 / (k + 1)) * (+x - ema)
    }
    const gap = n - last - 1
    return {
      id,
      c,
      short,
      mid,
      gap: last < 0 ? null : gap,
      intervals: gaps.length,
      M01: c / n,
      M02: gaps.length ? gaps.filter((g) => g <= gap).length / gaps.length : null,
      M04: ema,
      M06: (success + 2 * p) / (transitions + 2),
      M07: (2 * p + (c - short) * 0.5 + short) / (2 + (n - k) * 0.5 + k),
    }
  })
  const short = ranks(raw.map((a) => a.short)),
    middle = ranks(raw.map((a) => a.mid)),
    full = ranks(raw.map((a) => a.c))
  const scores = {
    M01: full,
    M02: ranks(
      raw.map((a) => a.M02),
      o.reverse,
    ),
    M03: ids.map((_, i) => (5 * short[i] + 3 * middle[i] + 2 * full[i]) / 10),
    M04: ranks(raw.map((a) => a.M04)),
    M06: ranks(raw.map((a) => a.M06)),
    M07: ranks(raw.map((a) => a.M07)),
  }
  const weights = spec.strategy === 'M08' ? o.weights : null
  if ((spec.strategy === 'M02' || weights?.M02) && raw.every((a) => a.M02 === null))
    throw Error((red ? r.front : r.back) + '没有完整遗漏间隔，请增加训练期数或关闭遗漏项')
  return raw.map((a, i) => {
    const parts = {
      M01: full[i],
      M02: scores.M02[i],
      M03: scores.M03[i],
      M04: scores.M04[i],
      M06: scores.M06[i],
      M07: scores.M07[i],
    }
    const score = weights
      ? factors.reduce((s, key) => s + parts[key] * weights[key], 0) /
        Object.values(weights).reduce((a, b) => a + b)
      : parts[spec.strategy === 'M05' || spec.strategy === 'M08' ? 'M01' : spec.strategy]
    return { ...a, parts, score }
  })
}
export function cooccurrence(rows: Draw[]) {
  const size = rows.length ? rules[gameOf(rows[0])].size + 1 : 34
  const pairs = Array.from({ length: size }, () => new Uint32Array(size))
  for (const d of rows)
    for (const a of d.redBalls) for (const b of d.redBalls) if (a !== b) pairs[a][b]++
  return pairs
}
type Candidate = Balls & { score: number; pairScore: number }
export function propose(rows: Draw[], spec: Spec, diagnostics = true) {
  const r = rules[spec.game ?? 'ssq']
  if (diagnostics) assertGame(rows, spec.game ?? 'ssq')
  const { include, exclude, blues, zones } = validate(spec)
  if (rows.length < spec.window) throw Error('训练数据不足')
  if (diagnostics) {
    const { gaps, dates } = quality(rows)
    if (gaps.length || dates.length) throw Error(gaps[0] || dates[0])
  }
  const red = singles(rows, true, spec),
    blue = singles(rows, false, spec),
    o = spec.options
  const byScore = (a: { score: number; id: number }, b: { score: number; id: number }) =>
    b.score - a.score || a.id - b.id
  const pool = red.filter((a) => !exclude.includes(a.id) && !include.includes(a.id)).sort(byScore)
  const availableBack = blue.filter((a) => !blues.length || blues.includes(a.id)).sort(byScore)
  // Enumerate unordered pairs once. Their sum is also the upper bound for pruning.
  const allowed: { id: number; second?: number; score: number }[] =
    r.backCount === 1
      ? availableBack
      : availableBack
          .flatMap((a, i) =>
            availableBack.slice(i + 1).map((b) => ({
              id: Math.min(a.id, b.id),
              second: Math.max(a.id, b.id),
              score: a.score + b.score,
            })),
          )
          .sort(byScore)
  const weight = spec.strategy === 'M05' || spec.strategy === 'M08' ? o.pair : 0
  const matrix = cooccurrence(rows)
  const unit = 100 / (r.pairs * rows.length)
  let maxPair = 0
  for (const line of matrix) for (const v of line) maxPair = Math.max(maxPair, v)
  const top: Candidate[] = []
  const hashes = new WeakMap<Candidate, string>()
  function tie(t: Candidate) {
    if (!hashes.has(t))
      hashes.set(
        t,
        bytesToHex(sha256(utf8ToBytes(JSON.stringify([spec.seed, ...t.redBalls, ...backs(t)])))),
      )
    return hashes.get(t)!
  }
  function compare(a: Candidate, b: Candidate) {
    if (a.score !== b.score) return b.score - a.score
    return tie(a) < tie(b) ? -1 : tie(a) > tie(b) ? 1 : 0
  }
  const counts = { available: 0, sum: 0, span: 0, odd: 0, zones: 0 }
  const chosen = include.slice()
  const cutoff = () => (top.length < spec.count ? -Infinity : top[top.length - 1].score)
  function search(index: number, single: number, pairs: number) {
    const remaining = r.count - chosen.length
    // Optimistic bound ignores restrictions and assigns the largest observed count to every missing pair.
    if (!diagnostics && top.length === spec.count) {
      let best = single + allowed[0].score
      for (let i = 0; i < remaining; i++) best += pool[index + i].score
      best += weight * unit * (pairs + maxPair * (r.pairs - (chosen.length * (chosen.length - 1)) / 2))
      if (best / (7 + weight) + 1e-9 < cutoff()) return
    }
    if (remaining) {
      for (let i = index; i <= pool.length - remaining; i++) {
        const a = pool[i]
        let extra = 0
        for (const v of chosen) extra += matrix[a.id][v]
        chosen.push(a.id)
        search(i + 1, single + a.score, pairs + extra)
        chosen.pop()
      }
      return
    }
    counts.available++
    let sum = 0,
      low = r.size + 1,
      high = 0,
      odd = 0,
      z1 = 0,
      z2 = 0
    for (const v of chosen) {
      sum += v
      odd += v % 2
      low = Math.min(low, v)
      high = Math.max(high, v)
      if (v <= r.zone) z1++
      else if (v <= r.zone * 2) z2++
    }
    if (sum < o.min || sum > o.max) return
    counts.sum++
    if (high - low < o.spanMin || high - low > o.spanMax) return
    counts.span++
    if (o.odd >= 0 && o.odd !== odd) return
    counts.odd++
    if (zones.length && (z1 !== zones[0] || z2 !== zones[1])) return
    counts.zones++
    const pairScore = pairs * unit
    for (const b of allowed) {
      const score = Math.round(((single + b.score + weight * pairScore) / (7 + weight)) * 1e9) / 1e9
      if (score < cutoff()) break
      const candidate = {
        redBalls: chosen.slice().sort((a, b) => a - b),
        blueBall: b.id,
        ...(b.second ? { blueBall2: b.second } : {}),
        score,
        pairScore,
      }
      if (top.length < spec.count || compare(candidate, top[top.length - 1]) < 0) {
        top.push(candidate)
        top.sort(compare)
        if (top.length > spec.count) top.pop()
      }
    }
  }
  const existing = chosen.reduce(
    (sum, v, i) => sum + chosen.slice(0, i).reduce((s, w) => s + matrix[v][w], 0),
    0,
  )
  search(
    0,
    chosen.reduce((s, v) => s + red[v - 1].score, 0),
    existing,
  )
  const available = counts.zones * allowed.length
  if (top.length < spec.count)
    throw Error(
      '候选不足，' +
        r.front +
        '按可用 / 和值 / 跨度 / 奇偶 / 三区剩余 ' +
        Object.values(counts).join(' → ') +
        '，完整组合仅 ' +
        available +
        ' 注',
    )
  return {
    red,
    blue,
    top,
    counts: diagnostics ? counts : null,
    available: diagnostics ? available : null,
    matrix,
  }
}
export type Proposal = ReturnType<typeof propose>
