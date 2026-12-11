import type { Result } from '../api'
import { formatDecimal, formatInteger } from '../format'
import { useLanguage } from '../i18n'

const reasons: Record<string, string> = {
  CORPORATE_ACTION: '公司行动撤单', SUSPENDED: '停牌', OUTSIDE_UNIVERSE: '不在股票池',
  DIRECTION_BLOCKED: '交易方向受限', PRICE_LIMIT: '涨跌停限制', OPEN_UNAVAILABLE: '开盘价不可用',
  ORDER_LIMIT: '订单数量限制', POSITION_LIMIT: '持仓限制', LOT_SIZE: '交易单位限制',
  INSUFFICIENT_CASH: '现金不足', INSUFFICIENT_SHARES: '可卖股数不足',
  VOLUME_LIMIT: '成交量限制', SLIPPAGE_OUTSIDE_LIMIT: '滑点后价格越界',
}
const adjustments = { DIVIDEND: '确认分红', SHARE_CHANGE: '股数变更', CASH_SETTLEMENT: '现金结算', PAYMENT: '应收到账', LEGACY_ACTION: '公司行动' }

export function ReplayEvents({ date, result, onAsset, previous, next }: {
  date: string
  result: Result
  onAsset: (asset: string) => void
  previous?: () => void
  next?: () => void
}) {
  const { t } = useLanguage()
  const decision = result.decisions?.find(item => item.trading_date === date)?.decision
  const shortfalls = result.order_shortfalls?.filter(item => item.trading_date === date) ?? []
  const actions = result.adjustments?.filter(item => item.trading_date === date) ?? []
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
        {!decision ? <p className="muted">{t('无决策记录')}</p> : decision.action === 'KEEP'
          ? <p>{t('保持当前策略指令')}</p>
          : decision.weights.length === 0 ? <p>{t('目标为空，清仓')}</p>
          : <ul>{decision.weights.map(item => <li key={item.asset_id}>
            <button className="text-link" onClick={() => onAsset(item.asset_id)}>{item.asset_id}</button>
            <span>{t('目标权重 {0}%', formatDecimal(item.weight_bps / 100))}</span>
          </li>)}</ul>}
      </div>
      <div><h4>{t('未成交委托')}</h4>
        {!shortfalls.length ? <p className="muted">{t('无未成交记录')}</p> : <ul>{shortfalls.map((item, index) => <li key={index}>
          <button className="text-link" onClick={() => onAsset(item.asset_id)}>{item.asset_id}</button>
          <span>{t(item.side === 'BUY' ? '买入' : '卖出')} · {t('{0} 股', formatInteger(item.shares))}</span>
          <span>{t(reasons[item.reason] ?? item.reason)}</span>
        </li>)}</ul>}
      </div>
      <div><h4>{t('公司行动')}</h4>
        {!actions.length ? <p className="muted">{t('无公司行动记录')}</p> : <ul>{actions.map((item, index) => <li key={index}>
          <button className="text-link" onClick={() => onAsset(item.asset_id)}>{item.asset_id}</button>
          <span>{t(adjustments[item.kind])}</span>
          <span>{t('现金 {0} · 应收 {1} · 股数 {2}', formatDecimal(item.cash_delta), formatDecimal(item.receivable_delta), formatInteger(item.shares_delta))}</span>
        </li>)}</ul>}
      </div>
    </div>
  </section>
}
