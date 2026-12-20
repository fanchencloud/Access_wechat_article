/**
 * 运行日志复制：把界面当前显示的日志行拼接为纯文本。
 *
 * 日志面板用虚拟滚动（DynamicScroller）只渲染可视行，DOM 选择/复制
 * 覆盖不到全量日志，且滚动即丢失选区；复制按钮直接读底层行数据
 * （含当前等级筛选结果），不受虚拟化影响。
 */
export type LogCopyRow = {
  time: string
  levelLabel: string
  message: string
}

export type LogCopySection = {
  title: string
  rows: LogCopyRow[]
}

export function formatLogRowForCopy(row: LogCopyRow): string {
  const time = String(row.time ?? '').trim()
  const level = String(row.levelLabel ?? '').trim()
  // 多行消息折叠为空格：粘贴后保持「一条日志一行」，便于按行归因。
  const message = String(row.message ?? '')
    .replace(/\r\n|\r|\n/g, ' ')
    .trim()
  return `[${time}] [${level}] ${message}`.trimEnd()
}

export function formatLogSectionsForCopy(sections: LogCopySection[]): string {
  const blocks: string[] = []
  for (const section of sections) {
    const rows = Array.isArray(section.rows) ? section.rows : []
    if (!rows.length) {
      continue
    }
    const title = String(section.title ?? '').trim()
    const lines = rows.map((row) => formatLogRowForCopy(row))
    blocks.push(title ? `【${title}】\n${lines.join('\n')}` : lines.join('\n'))
  }
  return blocks.join('\n\n')
}