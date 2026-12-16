import dltSource from './dlt.csv?raw'
import source from './ssq.csv?raw'
import { preview } from './codec'
import type { Dataset } from '../domain'
const batch = preview(source, 'csv', [], 'archive', 0)
if (batch.errors.length || batch.warnings.length || batch.skipped) throw Error('历史档案不完整')
export const archive = batch.added
const last = archive.at(-1)!
export const archiveSet: Dataset = {
  id: 'archive',
  kind: 'archive',
  game: 'ssq',
  name: '双色球历史库',
  revision: Number(last.issue),
  updatedAt: last.date,
}
export const kindLabel = { archive: '只读库', personal: '个人库', demo: '演示库' }

const dltBatch = preview(dltSource, 'csv', [], 'dlt-archive', 0, 'dlt')
if (dltBatch.errors.length || dltBatch.warnings.length || dltBatch.skipped)
  throw Error('大乐透档案异常 ' + (dltBatch.errors[0] ?? dltBatch.warnings[0]))
export const dltArchive = dltBatch.added
const tail = dltArchive.at(-1)!
export const dltSet: Dataset = {
  id: 'dlt-archive',
  game: 'dlt',
  name: '大乐透历史库',
  kind: 'archive',
  revision: Number(tail.issue),
  updatedAt: tail.date,
}
export const archives = { ssq: archive, dlt: dltArchive }
