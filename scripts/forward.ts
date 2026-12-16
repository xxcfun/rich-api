import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { archives } from '../src/data/archive'
import { inspectProject } from '../src/data/projectPlan'
import { digest } from '../src/engine/backtest'
import { evaluate, type Lock } from '../src/engine/evaluation'
const game = process.argv.includes('--dlt') ? 'dlt' : 'ssq'
const archive = archives[game]
const prefix = 'docs/reports/' + (game === 'dlt' ? 'dlt-' : '')
const file = prefix + 'forward-lock.json'
const output = prefix + 'forward-outcome.json'
if (!existsSync(file)) throw Error('缺少前瞻主方案，请恢复原文件 ' + file)
const plan: Lock = JSON.parse(readFileSync(file, 'utf8'))
const state = inspectProject(plan, archive)
console.log(
  plan.id,
  plan.registered,
  plan.selection.winner.strategy,
  plan.selection.winner.window,
  state.collected,
  '/',
  plan.selection.grid.horizon,
)
if (!state.ready) {
  if (existsSync(output)) throw Error('历史覆盖范围回退，请检查数据')
  console.log('新样本不足，尚未评估')
} else {
  const result = evaluate(plan, archive)
  if (existsSync(output)) {
    if (digest(JSON.parse(readFileSync(output, 'utf8'))) !== digest(result))
      throw Error('与原始结果不一致')
  } else writeFileSync(output, JSON.stringify(result, null, 2) + '\n', { flag: 'wx' })
  console.log('已验证', output)
}
