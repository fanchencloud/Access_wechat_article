import assert from 'node:assert/strict'
import test from 'node:test'

import {
  formatLogRowForCopy,
  formatLogSectionsForCopy,
  type LogCopySection,
} from '../utils/logCopy.ts'

test('单行日志拼接为 [时间] [等级] 消息', () => {
  assert.equal(
    formatLogRowForCopy({ time: '19:33:50', levelLabel: 'WARN', message: '搜一搜结果页轮询超时' }),
    '[19:33:50] [WARN] 搜一搜结果页轮询超时',
  )
})

test('多行消息折叠为空格：粘贴后一条日志一行', () => {
  assert.equal(
    formatLogRowForCopy({ time: '19:34:00', levelLabel: 'INFO', message: '第一行\n第二行\r\n第三行' }),
    '[19:34:00] [INFO] 第一行 第二行 第三行',
  )
})

test('空消息只保留时间与等级（去行尾空格）', () => {
  assert.equal(
    formatLogRowForCopy({ time: '19:34:00', levelLabel: 'INFO', message: '' }),
    '[19:34:00] [INFO]',
  )
})

test('多分栏拼接：空栏跳过，栏间空行分隔', () => {
  const sections: LogCopySection[] = [
    { title: '软件活动 / 主流程', rows: [{ time: '19:33:50', levelLabel: 'INFO', message: '甲' }] },
    { title: '单篇任务', rows: [] },
    { title: '单篇任务', rows: [{ time: '19:35:01', levelLabel: 'ERROR', message: '乙' }] },
  ]
  assert.equal(
    formatLogSectionsForCopy(sections),
    '【软件活动 / 主流程】\n[19:33:50] [INFO] 甲\n\n【单篇任务】\n[19:35:01] [ERROR] 乙',
  )
})

test('全部为空时返回空串（按钮侧据此提示失败）', () => {
  assert.equal(formatLogSectionsForCopy([]), '')
  assert.equal(
    formatLogSectionsForCopy([
      { title: '软件活动 / 主流程', rows: [] },
      { title: '单篇任务', rows: [] },
    ]),
    '',
  )
})

test('rows 缺失按空栏处理', () => {
  assert.equal(
    formatLogSectionsForCopy([
      { title: '软件活动 / 主流程', rows: undefined as unknown as LogCopySection['rows'] },
      { title: '单篇任务', rows: [{ time: '19:35:01', levelLabel: 'INFO', message: '乙' }] },
    ]),
    '【单篇任务】\n[19:35:01] [INFO] 乙',
  )
})