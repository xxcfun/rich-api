import Papa from 'papaparse'
import { pad, quality, backs, gameOf, type Game, type Draw } from '../domain'
const dltHeader = 'issue,date,front1,front2,front3,front4,front5,back1,back2'
const ssqHeader = 'issue,date,red1,red2,red3,red4,red5,red6,blueBall'
export type Format = 'csv' | 'json'
export interface Plan {
  game: Game
  id: string
  revision: number
  total: number
  skipped: number
  added: Draw[]
  errors: string[]
  warnings: string[]
}
export function encode(
  rows: Draw[],
  format: Format,
  game: Game = rows.length ? gameOf(rows[0]) : 'ssq',
) {
  const dlt = game === 'dlt'
  const header = dlt ? dltHeader : ssqHeader
  return format === 'json'
    ? JSON.stringify(
        dlt
          ? rows.map((d) => ({
              issue: d.issue,
              date: d.date,
              frontBalls: d.redBalls,
              backBalls: backs(d),
            }))
          : rows,
        null,
        2,
      )
    : [
        header,
        ...rows.map((d) => [d.issue, d.date, ...d.redBalls.map(pad), ...backs(d).map(pad)].join(',')),
      ].join('\r\n')
}
function parseRow(value: unknown, csv: boolean, game: Game): Draw {
  if (csv && Array.isArray(value)) {
    const fields = value.map((s) => String(s).trim())
    if (fields.length !== 9) throw Error('FIELDS 每行应有 9 列')
    const balls = fields.slice(2).map((v) => (/^\d{1,2}$/.test(v) ? Number(v) : NaN))
    value =
      game === 'dlt'
        ? { issue: fields[0], date: fields[1], frontBalls: balls.slice(0, 5), backBalls: balls.slice(5) }
        : { issue: fields[0], date: fields[1], redBalls: balls.slice(0, 6), blueBall: balls[6] }
  }
  if (game === 'dlt') {
    if (
      !value ||
      typeof value !== 'object' ||
      Object.keys(value).sort().join() !== 'backBalls,date,frontBalls,issue'
    )
      throw Error('FIELDS 大乐透须提供 issue、date、frontBalls、backBalls')
    const { issue, date, frontBalls, backBalls } = value as {
      issue: string
      date: string
      frontBalls: number[]
      backBalls: number[]
    }
    if (typeof issue !== 'string' || !/^\d{5}$/.test(issue) || issue.endsWith('000'))
      throw Error('ISSUE 大乐透期号应为 YYNNN')
    if (
      typeof date !== 'string' ||
      !/^\d{4}-\d\d-\d\d$/.test(date) ||
      !Number.isFinite(Date.parse(date)) ||
      new Date(date).toISOString().slice(0, 10) !== date
    )
      throw Error('DATE 日期应为有效的 YYYY-MM-DD')
    function zone(list: number[], count: number, max: number, name: string) {
      if (
        !Array.isArray(list) ||
        list.length !== count ||
        new Set(list).size !== count ||
        list.some((v) => !Number.isInteger(v) || v < 1 || v > max)
      )
        throw Error(name + '须为 ' + count + ' 个 01–' + max + ' 的不重复整数')
      return [...list].sort((a, b) => a - b)
    }
    const redBalls = zone(frontBalls, 5, 35, '前区')
    const [blueBall, blueBall2] = zone(backBalls, 2, 12, '后区')
    return { issue, date, redBalls, blueBall, blueBall2 }
  }
  if (
    !value ||
    typeof value !== 'object' ||
    Object.keys(value).sort().join() !== 'blueBall,date,issue,redBalls'
  )
    throw Error('FIELDS 请核对四个 JSON 字段')
  const { issue, date, redBalls, blueBall } = value as Draw
  if (typeof issue !== 'string' || !/^\d{7}$/.test(issue) || issue.endsWith('000'))
    throw Error('ISSUE 期号应为 YYYYNNN，序号从 001 开始')
  if (
    typeof date !== 'string' ||
    !/^\d{4}-\d\d-\d\d$/.test(date) ||
    !Number.isFinite(Date.parse(date)) ||
    new Date(date).toISOString().slice(0, 10) !== date
  )
    throw Error('DATE 日期应为有效的 YYYY-MM-DD')
  if (
    !Array.isArray(redBalls) ||
    redBalls.length !== 6 ||
    redBalls.some((n) => !Number.isInteger(n) || n < 1 || n > 33)
  )
    throw Error('RED_RANGE 红球须为 6 个 01–33 的整数')
  if (new Set(redBalls).size !== 6) throw Error('RED_DUPLICATE 同期红球不能重复')
  if (!Number.isInteger(blueBall) || blueBall < 1 || blueBall > 16)
    throw Error('BLUE_RANGE 蓝球须为 01–16 的整数')
  return { issue, date, redBalls: [...redBalls].sort((a, b) => a - b), blueBall }
}
function summary(d: Draw) {
  return [d.date, ...d.redBalls.map(pad), '+', ...backs(d).map(pad)].join(' ')
}
export function preview(
  text: string,
  format: Format,
  existing: Draw[],
  id: string,
  revision: number,
  game: Game = 'ssq',
): Plan {
  const header = game === 'dlt' ? dltHeader : ssqHeader
  const csv = format === 'csv'
  text = text.replace(/^\uFEFF/, '').trimEnd()
  let records: unknown
  if (csv) {
    const parsed = Papa.parse<string[]>(text, { delimiter: ',', skipEmptyLines: false })
    if (parsed.errors.length) throw Error('CSV 格式错误，请检查引号及换行')
    const keys = parsed.data.shift()
    if (keys?.map((v) => v.trim()).join() !== header || keys.length !== 9)
      throw Error('表头应为 ' + header)
    records = parsed.data
  } else {
    try {
      records = JSON.parse(text)
    } catch {
      throw Error('JSON 语法错误，请检查引号、逗号及括号')
    }
  }
  if (!Array.isArray(records) || !records.length)
    throw Error('文件需要包含至少一条记录，JSON 根节点须为数组')
  if (records.length > 50000) throw Error('超过 50,000 条，请拆分文件')
  const all = new Map(existing.map((d) => [d.issue, d]))
  const plan: Plan = {
    game,
    id,
    revision,
    total: records.length,
    added: [],
    skipped: 0,
    errors: [],
    warnings: [],
  }
  records.forEach((v, i) => {
    try {
      const row = parseRow(v, csv, game),
        before = all.get(row.issue)
      if (before) {
        if (summary(before) !== summary(row))
          throw Error(
            'ISSUE_CONFLICT ' + row.issue + ' 冲突，原值 ' + summary(before) + '，新值 ' + summary(row),
          )
        plan.skipped++
      } else {
        all.set(row.issue, row)
        plan.added.push(row)
      }
    } catch (e) {
      plan.errors.push(
        '第 ' + (i + (csv ? 2 : 1)) + (csv ? ' 行' : ' 项') + ' · ' + (e as Error).message,
      )
    }
  })
  const { gaps, dates } = quality([...all.values()].sort((a, b) => +a.issue - +b.issue))
  plan.warnings = [...gaps, ...dates]
  return plan
}
