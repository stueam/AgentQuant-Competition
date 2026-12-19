import type { Schema } from '../api'

type FinancingEvent = Schema['FinancingEvent']

export const riskLabels: Record<string, string> = {
  NORMAL: '正常', WARNING: '融资预警', FORCED_LIQUIDATION: '强制平仓中',
  BANKRUPT: '账户破产 / 清算中', DEFAULTED: '清算完成 / 仍有欠款',
}
export const financingLabels = {
  BORROW: '融资借入', REPAY: '偿还债务', INTEREST: '利息计提', RISK_STATUS: '风控状态变更',
  MODE_CHANGE: '融资模式变更',
}

export const instructionLabels = { BORROW: '申请借款', REPAY_ALL: '申请全部还款', REPAY: '申请还款' }
export const statusLabels = { REJECTED: '已拒绝', PARTIAL: '部分执行', FILLED: '已执行' }
export const sourceLabels = { STRATEGY: '玩家主动', RISK_CONTROL: '系统风控', SYSTEM: '系统自动' }
export const reasonLabels: Record<string, string> = {
  CREDIT_LIMIT: '可借额度不足', INSUFFICIENT_CASH: '现金不足', NO_DEBT: '没有剩余债务', RISK_CONTROL: '风控禁止借款',
}

export function tradeLabel(trade: Pick<Schema['Trade'], 'source' | 'side'>) {
  if (trade.source === 'RISK_CONTROL') return '系统强平'
  return trade.side === 'BUY' ? '买入' : '卖出'
}

// Multiple identical repayments can occur at the same open, one per sale.
export function financingRows(events: readonly FinancingEvent[]) {
  const counts = new Map<string, number>()
  return events.map(event => {
    const id = [event.trading_date, event.phase, event.kind, event.source, event.principal_delta, event.interest_delta].join(':')
    const occurrence = (counts.get(id) ?? 0) + 1
    counts.set(id, occurrence)
    return { event, key: `${id}:${occurrence}` }
  })
}
