import type { Result } from '../api'
import { formatDecimal, formatInteger } from '../format'
import { useLanguage } from '../i18n'
import { financingLabels, riskLabels } from './financing'

const reasons: Record<string, string> = {
  CORPORATE_ACTION: '公司行动撤单', SUSPENDED: '停牌', OUTSIDE_UNIVERSE: '不在股票池',
  DIRECTION_BLOCKED: '交易方向受限', PRICE_LIMIT: '涨跌停限制', OPEN_UNAVAILABLE: '开盘价不可用',
  ORDER_LIMIT: '订单数量限制', POSITION_LIMIT: '持仓限制', LOT_SIZE: '交易单位限制',
  INSUFFICIENT_CASH: '现金不足', INSUFFICIENT_SHARES: '可卖股数不足',
  VOLUME_LIMIT: '成交量限制', SLIPPAGE_OUTSIDE_LIMIT: '滑点后价格越界',
  LEVERAGE_LIMIT: '达到含费杠杆上限', RISK_CONTROL_CANCELLED: '系统风控接管，原调仓单已取消',
}
const adjustments = { DIVIDEND: '确认分红', SHARE_CHANGE: '股数变更', CASH_SETTLEMENT: '现金结算', PAYMENT: '应收到账', LEGACY_ACTION: '公司行动' }

export function ReplayEvents({ date, result, onAsset, previous, next }: Readonly<{
  date: string
  result: Result
  onAsset: (asset: string) => void
  previous?: () => void
  next?: () => void
}>) {
  const { t } = useLanguage()
  const decision = result.decisions?.find(item => item.trading_date === date)?.decision
  const shortfalls = result.order_shortfalls?.filter(item => item.trading_date === date) ?? []
  const actions = result.adjustments?.filter(item => item.trading_date === date) ?? []
  const financing = result.financing?.filter(item => item.trading_date === date) ?? []
  function renderDecision() {
    if (!decision) return <p className="muted">{t('无决策记录')}</p>
    if (decision.action === 'KEEP') return <p>{t('保持当前策略指令')}</p>
    if (!decision.weights.length) return <p>{t('目标为空，清仓')}</p>
    return <ul>{decision.weights.map(item => <li key={item.asset_id}>
      <button className="text-link" onClick={() => onAsset(item.asset_id)}>{item.asset_id}</button>
      <span>{t('目标权重 {0}%', formatDecimal(item.weight_bps / 100))}</span>
    </li>)}</ul>
  }
  return <section className="replay-events" aria-label={t('当日 Trace')}>
    <header><h3>{t('当日 Trace')}</h3><time dateTime={date}>{date}</time>
      <nav aria-label={t('事件跳转')}>
        <button className="button secondary" disabled={!previous} onClick={previous}>{t('上一事件日')}</button>
        <button className="button secondary" disabled={!next} onClick={next}>{t('下一事件日')}</button>
      </nav>
    </header>
    <p className="muted">{t('事件跳转包含调仓决策、成交、未成交和公司行动。收盘决策用于下一交易日。')}</p>
    <div className="replay-event-grid" key={date}>
      <div><h4>{t('收盘决策')}</h4>
        {renderDecision()}
      </div>
      {(decision?.financing || decision?.financing_mode) && <div><h4>{t('玩家融资指令')}</h4>
        {decision.financing_mode && <p>{t('融资模式')} · {t(decision.financing_mode === 'manual' ? '自主' : '自动')}</p>}
        {decision.financing && <p>{t(decision.financing.action === 'BORROW' ? '申请借款' : decision.financing.action === 'REPAY_ALL' ? '申请全部还款' : '申请还款')}
          {'amount' in decision.financing && <> · {formatDecimal(decision.financing.amount)}</>}</p>}
      </div>}
      <div><h4>{t('未成交委托')}</h4>
        {!shortfalls.length ? <p className="muted">{t('无未成交记录')}</p> : <ul>{shortfalls.map(item => <li key={`${item.asset_id}:${item.side}:${item.reason}`}>
          <button className="text-link" onClick={() => onAsset(item.asset_id)}>{item.asset_id}</button>
          <span>{t(item.source === 'RISK_CONTROL' ? '系统强平' : item.side === 'BUY' ? '买入' : '卖出')} · {t('{0} 股', formatInteger(item.shares))}</span>
          <span>{t(reasons[item.reason] ?? item.reason)}</span>
        </li>)}</ul>}
      </div>
      <div><h4>{t('公司行动')}</h4>
        {!actions.length ? <p className="muted">{t('无公司行动记录')}</p> : <ul>{actions.map(item => <li key={`${item.action_id}:${item.kind}`}>
          <button className="text-link" onClick={() => onAsset(item.asset_id)}>{item.asset_id}</button>
          <span>{t(adjustments[item.kind])}</span>
          <span>{t('现金 {0} · 应收 {1} · 股数 {2}', formatDecimal(item.cash_delta), formatDecimal(item.receivable_delta), formatInteger(item.shares_delta))}</span>
        </li>)}</ul>}
      </div>
      {!!financing.length && <div><h4>{t('融资与风控记录')}</h4><ul>{financing.map((event, index) => <li key={index}>
        <span>{t(event.phase === 'CLOSE' ? '收盘' : '开盘')} · {t(financingLabels[event.kind])} · {t(riskLabels[event.risk_status ?? 'NORMAL'])}</span>
        <span>{t('本金变化')} {formatDecimal(event.principal_delta ?? 0)} · {t('应付利息变化')} {formatDecimal(event.interest_delta ?? 0)}</span>
        {event.requested_amount != null && <span>{t('申请金额')} {formatDecimal(event.requested_amount)} · {t('执行金额')} {formatDecimal(event.executed_amount ?? 0)} · {t(event.status === 'REJECTED' ? '已拒绝' : event.status === 'PARTIAL' ? '部分执行' : '已执行')}</span>}
        {event.source && <span>{t(event.source === 'STRATEGY' ? '玩家主动' : event.source === 'RISK_CONTROL' ? '系统风控' : '系统自动')}</span>}
        {event.reason && <span>{t(({ CREDIT_LIMIT: '可借额度不足', INSUFFICIENT_CASH: '现金不足', NO_DEBT: '没有剩余债务', RISK_CONTROL: '风控禁止借款' } as Record<string, string>)[event.reason] ?? event.reason)}</span>}
        {event.note && <span>{event.note}</span>}
      </li>)}</ul></div>}
    </div>
  </section>
}
