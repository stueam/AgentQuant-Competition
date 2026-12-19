export const riskLabels: Record<string, string> = {
  NORMAL: '正常', WARNING: '融资预警', FORCED_LIQUIDATION: '强制平仓中',
  BANKRUPT: '账户破产 / 清算中', DEFAULTED: '清算完成 / 仍有欠款',
}
export const financingLabels = {
  BORROW: '融资借入', REPAY: '偿还债务', INTEREST: '利息计提', RISK_STATUS: '风控状态变更',
  MODE_CHANGE: '融资模式变更',
}
