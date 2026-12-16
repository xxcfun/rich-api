import { readFileSync } from 'node:fs'
import { defaults, models, describe, type Model } from '../src/engine/models'
import { generate, strategies, version, type Config } from '../src/engine/backtest'
import { backs, type Game, type Draw } from '../src/domain'

const { game, rows }: { game: Game; rows: Draw[] } = JSON.parse(readFileSync(0, 'utf8'))
const config: Config = {
  game,
  strategy: 'M01',
  start: rows[30].issue,
  end: rows.at(-1)!.issue,
  window: 30,
  mode: 'rolling',
  count: 1,
  repeats: 10000,
  seed: game + '-2026',
  split: '验证',
  options: defaults(game),
}
const output = (['M01', ...Object.keys(models)] as ('M01' | Model)[]).map((strategy) => {
  const tickets = []
  for (let t = config.window; t <= rows.length; t++) {
    const pick = generate(rows.slice(t - config.window, t), strategy, 1, { ...config, strategy })[0]
    tickets.push({ front: pick.redBalls, back: backs(pick) })
  }
  return { name: strategy + ' ' + describe(strategies[strategy], game), tickets }
})
process.stdout.write(JSON.stringify({ version, seed: config.seed, output }))
