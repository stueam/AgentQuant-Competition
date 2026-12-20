import { useMutation, useQuery } from '@tanstack/react-query'
import { Download } from 'lucide-react'
import { lazy, Suspense } from 'react'
import { api } from '../api'
import type { Result } from '../api'
import { formatMoney } from '../format'
import { useLanguage } from '../i18n'
import { resultPart } from '../queries'
import { Feedback, Loading } from '../ui'
import { riskLabels } from './financing'

const TradeReplay = lazy(() => import('./trade-replay'))
const adjustmentLabels = {
  DIVIDEND: '确认分红',
  SHARE_CHANGE: '股数变更',
  CASH_SETTLEMENT: '现金结算',
  PAYMENT: '应收到账',
  LEGACY_ACTION: '公司行动',
}

export function ResultReplay({ scope, runId, officialResult, testWindow }: Readonly<{
  scope: string
  runId: string
  officialResult?: Result
  testWindow?: 'quick' | 'full'
}>) {
  const { t } = useLanguage()
  const auth = scope !== 'demo'
  const official = officialResult !== undefined
  const replay = useQuery(resultPart(scope, runId, 'replay', signal =>
    official ? api.officialReplay(runId, signal) : api.replay(runId, signal, auth)))
  const validation = useQuery({
    ...resultPart(scope, runId, 'result', signal => api.result(runId, signal, auth)),
    enabled: !official,
  })
  const result = officialResult ?? validation.data
  const download = useMutation({
    mutationFn: () => api.trace(runId, auth, official),
    onSuccess: blob => {
      const url = URL.createObjectURL(blob)
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = `trace-${runId}.jsonl`
      anchor.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    },
  })
  return <>
    {result?.input_window && <p className="muted">
      {t('输入区间')} {result.input_window.input_start_date} — {result.input_window.end_date} · {t('预热交易日')} {result.input_window.warmup_days} · {t('计分区间')} {result.input_window.scoring_start_date} — {result.input_window.end_date}
    </p>}
    {replay.error && <Feedback error={replay.error} retry={() => { replay.refetch() }} />}
    {validation.error && <Feedback error={validation.error} retry={() => { validation.refetch() }} />}
    {(replay.isPending || (!official && validation.isPending)) && <Loading>{t('正在读取回放…')}</Loading>}
    {replay.data && result && <Suspense fallback={<Loading>{t('正在加载交易回放…')}</Loading>}>
      <TradeReplay key={runId} market={replay.data} result={result} testWindow={testWindow} actions={
        <button className="button secondary" disabled={download.isPending} onClick={() => download.mutate()}>
          <Download size={15} aria-hidden="true" />
          {download.isPending ? t('正在导出…') : t('导出 Trace')}
        </button>
      } />
    </Suspense>}
    {download.error && <Feedback error={download.error} />}
    {result?.accounts?.some(account => account.financing_enabled) && <section className="panel">
      <h2>{t('融资账户')}</h2>
      <dl className="metrics">
        <div><dt>{t('累计融资利息')}</dt><dd>{formatMoney(result.metrics.total_interest ?? 0)}</dd></div>
        <div><dt>{t('期末债务')}</dt><dd>{formatMoney(result.metrics.final_debt ?? 0)}</dd></div>
        <div><dt>{t('风控状态')}</dt><dd>{t(riskLabels[result.accounts.at(-1)?.risk_status ?? 'NORMAL'])}</dd></div>
      </dl>
    </section>}
    {!!result?.adjustments?.length && <details className="panel">
      <summary>{t('公司行动 · {0} 条', result.adjustments.length)}</summary>
      <div className="table-scroll">
        <table>
          <thead><tr><th>{t('日期')}</th><th>{t('标的')}</th><th>{t('事项')}</th><th>{t('现金变动')}</th><th>{t('应收变动')}</th><th>{t('股数变动')}</th></tr></thead>
          <tbody>{result.adjustments.map(item => <tr key={`${item.trading_date}:${item.action_id}:${item.kind}`}>
            <td>{item.trading_date}</td><td>{item.asset_id}</td><td>{t(adjustmentLabels[item.kind])}</td>
            <td>{formatMoney(item.cash_delta)}</td><td>{formatMoney(item.receivable_delta)}</td>
            <td>{item.shares_delta}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </details>}
  </>
}
