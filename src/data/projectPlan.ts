import { inspect, type Lock } from '../engine/evaluation'
import { rules, type Draw } from '../domain'

// Pin the original registration separately so a missing or replaced file
// cannot silently start another experiment during an archive refresh.
const projectId = {
  dlt: 'b8100e47ca114e50d340e34f9da4aca2246fce4444ddf3cae1bb117c9c177a10',
  ssq: '8c69c564fb0f4a31aa3c5c579cc792576f9fd1be3dcac765cbf498254cee6a65',
}
export function inspectProject(plan: Lock, rows: Draw[]) {
  const game = plan.selection.grid.game ?? 'ssq'
  if (
    plan.id !== projectId[game] ||
    plan.datasetId !== rules[game].archive ||
    plan.selection.grid.mode !== 'future'
  )
    throw Error('前瞻主方案与原始登记不匹配')
  return inspect(plan, rows)
}
