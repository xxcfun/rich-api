import { rules, gameOf, consecutive, numbers, type Draw, type Color } from '../domain'
const primes = new Set([2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31])
export function structure(d: Draw, prev?: Draw) {
  const rule = rules[gameOf(d)],
    a = d.redBalls,
    count = (fn: (n: number) => boolean) => a.filter(fn).length
  const before = prev && consecutive(prev, d) ? prev.redBalls : null
  const differences = new Set<number>()
  let pairs = 0,
    runs = 0
  a.forEach((v, i) => {
    for (let j = 0; j < i; j++) differences.add(v - a[j])
    if (v === a[i - 1] + 1) {
      pairs++
      if (a[i - 1] !== a[i - 2] + 1) runs++
    }
  })
  const odd = count((n) => n % 2 === 1),
    big = count((n) => n >= rule.big),
    prime = count((n) => primes.has(n)),
    one = +a.includes(1)
  return {
    sum: a.reduce((s, n) => s + n, 0),
    span: a.at(-1)! - a[0],
    odd,
    even: a.length - odd,
    big,
    small: a.length - big,
    zones: [0, 1, 2].map((k) => count((n) => Math.floor((n - 1) / rule.zone) === k)),
    mod: [0, 1, 2].map((k) => count((n) => n % 3 === k)),
    prime,
    composite: a.length - prime - one,
    one,
    repeat: before ? count((n) => before.includes(n)) : null,
    neighbor: before ? count((n) => before.some((x) => Math.abs(x - n) === 1)) : null,
    ac: differences.size - (a.length - 1),
    pairs,
    runs,
    tails: numbers(10).filter((k) => count((n) => n % 10 === k - 1) > 1).length,
  }
}
export function heat(z: number, n: number, p: number) {
  return n * p < 5 || n * (1 - p) < 5 ? '样本不足' : z >= 1.5 ? '热' : z <= -1.5 ? '冷' : '温'
}
export function statistics(history: Draw[], start: number, color: Color) {
  if (start < 0 || start >= history.length) return []
  const rule = rules[gameOf(history[start])],
    n = history.length - start,
    p = color === 'red' ? rule.count / rule.size : rule.backCount / rule.backSize
  return numbers(color === 'red' ? rule.size : rule.backSize).map((number) => {
    let last = -1,
      segment = 0
    const intervals: number[] = [],
      hits: string[] = []
    // Each cell: 0 = hit, positive = exact omission, negative = lower bound.
    const cells = new Int32Array(n)
    history.forEach((d, i) => {
      if (i && !consecutive(history[i - 1], d)) {
        last = -1
        segment = i
      }
      const hit =
        color === 'red' ? d.redBalls.includes(number) : d.blueBall === number || d.blueBall2 === number
      if (hit) {
        if (i >= start) {
          hits.push(d.issue)
          if (last >= start) intervals.push(i - last - 1)
        }
        last = i
      }
      if (i >= start) cells[i - start] = last < 0 ? -(i - segment + 1) : i - last
    })
    const c = hits.length,
      z = (c - n * p) / Math.sqrt(n * p * (1 - p)),
      current = cells[n - 1],
      m = intervals.length
    const sorted = intervals.slice().sort((a, b) => a - b)
    const mean = m ? intervals.reduce((s, v) => s + v, 0) / m : null
    return {
      number,
      c,
      f: c / n,
      z,
      heat: heat(z, n, p),
      current,
      hits,
      cells,
      intervals,
      mean,
      max: sorted.at(-1) ?? null,
      median: m ? (sorted[Math.floor((m - 1) / 2)] + sorted[Math.floor(m / 2)]) / 2 : null,
      sd: m >= 2 ? Math.sqrt(intervals.reduce((s, v) => s + (v - mean!) ** 2, 0) / (m - 1)) : null,
      percentile: current >= 0 && m ? intervals.filter((v) => v <= current).length / m : null,
      ratio: current >= 0 && mean ? current / mean : null,
    }
  })
}
export type Stat = ReturnType<typeof statistics>[number]
export function compute(history: Draw[], start: number, color: Color) {
  const structures = history.slice(start).map((d, i) => ({
    ...structure(d, history[i + start - 1]),
    issue: d.issue,
    gap: i > 0 && !consecutive(history[i + start - 1], d),
  }))
  return { structures, stats: statistics(history, start, color) }
}
export type Report = ReturnType<typeof compute>
export const omission = (n: number) => (n < 0 ? '≥' + -n : String(n))
