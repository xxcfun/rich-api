export type Game = 'ssq' | 'dlt'
export const rules = {
  ssq: {
    name: '双色球',
    front: '红球',
    back: '蓝球',
    size: 33,
    count: 6,
    backSize: 16,
    backCount: 1,
    zone: 11,
    big: 17,
    min: 21,
    max: 183,
    pairs: 15,
    archive: 'archive',
    demo: 'demo',
    personal: 'personal',
  },
  dlt: {
    name: '大乐透',
    front: '前区',
    back: '后区',
    size: 35,
    count: 5,
    backSize: 12,
    backCount: 2,
    zone: 12,
    big: 18,
    min: 15,
    max: 165,
    pairs: 10,
    archive: 'dlt-archive',
    demo: 'dlt-demo',
    personal: 'dlt-personal',
  },
} as const
// Preserve the persisted SSQ row and ticket layout, including historical hashes.
export interface Balls {
  redBalls: number[]
  blueBall: number
  blueBall2?: number
}
export function gameOf(d: Balls): Game {
  return d.blueBall2 === undefined ? 'ssq' : 'dlt'
}
export function backs(d: Balls) {
  return d.blueBall2 === undefined ? [d.blueBall] : [d.blueBall, d.blueBall2]
}
export function backHits(actual: Balls, t: Balls) {
  if (actual.blueBall2 === undefined) return Number(actual.blueBall === t.blueBall)
  return backs(t).filter((n) => n === actual.blueBall || n === actual.blueBall2).length
}
export function assertGame(rows: Draw[], game: Game) {
  if (rows.some((d) => gameOf(d) !== game || d.redBalls.length !== rules[game].count))
    throw Error('彩种与数据不一致')
}
export interface Draw extends Balls {
  issue: string
  date: string
}
export interface Dataset {
  id: string
  name: string
  kind: 'demo' | 'personal' | 'archive'
  revision: number
  updatedAt: string
  game: Game
}
export type Color = 'red' | 'blue'
export const pad = (n: number) => String(n).padStart(2, '0')
export const percent = (n: number) => (100 * n).toFixed(2) + '%'
export const numbers = (n: number) => Array.from({ length: n }, (_, i) => i + 1)
export function consecutive(a: Draw, b: Draw) {
  const yearDiff = Number(b.issue.slice(0, -3)) - Number(a.issue.slice(0, -3))
  return yearDiff === 0
    ? Number(b.issue) === Number(a.issue) + 1
    : yearDiff === 1 && b.issue.endsWith('001')
}
export function quality(rows: Draw[]) {
  const gaps: string[] = [],
    dates: string[] = []
  rows.forEach((d, i) => {
    const prev = rows[i - 1]
    if (prev && !consecutive(prev, d)) gaps.push(prev.issue + ' 至 ' + d.issue + ' 之间疑似缺期')
    if (
      d.date.slice(0, 4) !== (gameOf(d) === 'dlt' ? '20' : '') + d.issue.slice(0, -3) ||
      (prev && prev.date >= d.date)
    )
      dates.push(d.issue + ' 日期异常，请核对年份和先后顺序')
  })
  return { gaps, dates }
}

export const disputedDates = [
  '2004080',
  '2004113',
  '2004114',
  '2005017',
  '2005064',
  '2006050',
  '2006084',
]
