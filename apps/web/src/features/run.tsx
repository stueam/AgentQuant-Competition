import { useLanguage } from '../i18n'
import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Copy, TrendingUp } from 'lucide-react'
import { lazy, Suspense, useEffect, useState } from 'react'
import { Link, useLocation, useOutletContext, useParams } from 'react-router-dom'
import { api } from '../api'
import type { Result, Run, Submission } from '../api'
import { formatInteger, formatMoney, formatPercent, formatTime } from '../format'
import { catalogQuery, datasetQuery, isPending, resultPart, runQuery } from '../queries'
import type { ValidationAccess } from '../session'
import { Feedback, Loading } from '../ui'
import type { WorkspaceState } from './workspace'
import { versionLabel } from './workspace'
import { rememberRun } from './run-history'
import { ResultReplay } from './result-replay'

const EquityChart = lazy(() => import('./equity-chart'))
const statuses: Record<Run['status'], string> = {
  QUEUED: '排队中', RUNNING: '运行中', SUCCEEDED: '已完成', FAILED: '评测失败',
}
const pageSize = 25

export default function RunPage() {
  const { scope } = useOutletContext<ValidationAccess>()
  const { runId = '' } = useParams()
  return <RunView key={`${scope}:${runId}`} scope={scope} runId={runId} />
}

function RunView({ scope, runId }: { scope: string; runId: string }) {
  const { t } = useLanguage()
  const location = useLocation()
  const incoming = location.state as { workspace?: WorkspaceState; submission?: Submission; historyPage?: number } | null
  const workspace = incoming?.workspace?.scope === scope ? incoming.workspace : undefined
  const run = useQuery({
    ...runQuery(scope, runId),
    refetchInterval: ({ state }) => !state.error && navigator.onLine && isPending(state.data) ? 2_000 : false,
  })
  const catalog = useQuery(catalogQuery)
  useEffect(() => {
    if (run.data) rememberRun(scope, run.data.id, run.data.created_at)
  }, [run.data, scope])
  const provided = workspace && incoming?.submission?.id === run.data?.submission_id ? incoming?.submission : undefined
  const detail = useQuery({
    queryKey: ['participant', scope, 'submission', run.data?.submission_id],
    queryFn: ({ signal }) => api.submission(run.data!.submission_id, signal, scope !== 'demo'),
    enabled: !!run.data && !provided,
  })
  const submission = provided ?? detail.data
  const teamDatasets = useQuery(datasetQuery(scope))
  const dataset = (scope === 'demo' ? catalog.data?.datasets : teamDatasets.data)?.find(item => item.id === run.data?.dataset_id)
  const [copyStatus, setCopyStatus] = useState('')

  return (
    <>
      <Link to={incoming?.historyPage ? '/runs?page=' + incoming.historyPage : '/'} state={workspace ? { workspace } : undefined} className="text-link back-link">
        <ArrowLeft size={16} aria-hidden="true" />{incoming?.historyPage ? t("返回验证历史") : t("返回策略验证")} </Link>
      <header className="page-heading run-heading">
        <div className="run-title-line">
          <h1>{t("验证结果")}</h1>
          {run.data && <span className={`badge status-${run.data.status.toLowerCase()}`} role="status">
            <span className="status-dot" aria-hidden="true" />{t(statuses[run.data.status])}
          </span>}
        </div>
        {run.data && <div className="run-context"><strong>{submission?.name ?? t("策略版本")} · {submission ? versionLabel(submission) : run.data.submission_id}</strong>
          <span>{dataset && t(dataset.name)} <code>{run.data.dataset_id}</code></span><span>{t("规则")} <code>{run.data.rules_version}</code></span>
          {!workspace && submission && <Link className="text-link" to="/" state={{ selected: submission, scope }}>{t("在工作台选中此版本")}</Link>}</div>}
        {detail.error && <Feedback error={detail.error} retry={() => void detail.refetch()} />}
      </header>
      {run.isPending && <Loading>{t("正在读取验证任务…")}</Loading>}
      {run.isError && <Feedback error={run.error} retry={() => void run.refetch()} />}
      {run.data?.test_window && <p className="muted">{t(run.data.test_window === 'quick' ? '2 个月快速测试' : '一年完整测试')}</p>}
      {run.data?.status === 'SUCCEEDED' && <ResultDetails scope={scope} runId={runId} testWindow={run.data.test_window} />}
      {run.data && (
        <details className="run-panel" open={run.data.status !== 'SUCCEEDED' ? true : undefined}>
          <summary>{t("任务详情")}</summary>
          <dl className="metadata">
            <div><dt>{t("策略版本")}</dt><dd>{submission && <>{submission.name}{submission.version != null && <> · {versionLabel(submission)}</>}<br /></>}<code>{run.data.submission_id}</code></dd></div>
            <div><dt>{t("验证数据")}</dt><dd>{dataset && <>{t(dataset.name)}<br /></>}<code>{run.data.dataset_id}</code></dd></div>
            <div><dt>{t("规则版本")}</dt><dd><code>{run.data.rules_version}</code></dd></div>
            <div><dt>{t("创建时间（北京时间）")}</dt><dd><time dateTime={run.data.created_at}>{formatTime(run.data.created_at)}</time></dd></div>
            <div><dt>{t("任务 ID")}</dt><dd><code>{runId}</code></dd></div>
          </dl>
          <div className="row-actions">
            <button type="button" className="button secondary" onClick={async () => {
              try { await navigator.clipboard.writeText(runId); setCopyStatus("任务 ID 已复制") }
              catch { setCopyStatus("复制失败，可选中上方 ID 手动复制") }
            }}><Copy size={16} aria-hidden="true" />{t("复制任务 ID")}</button>
          </div>
          <p className="muted" role="status">{t(copyStatus)}</p>
          <RunDiagnostics scope={scope} run={run.data} />
          {isPending(run.data) && !run.isError && <p className="muted">{t("最近读取")} {formatTime(new Date(run.dataUpdatedAt).toISOString())}</p>}
          {run.data.status === 'FAILED' && (
            <div className="feedback" role="alert">{t(run.data.error?.message ?? "评测未能完成。")} {run.data.error && <code>{run.data.error.code}</code>}</div>
          )}
        </details>
      )}
    </>
  )
}

function ResultDetails({ scope, runId, testWindow }: { scope: string; runId: string; testWindow?: 'quick' | 'full' }) {
  const { t } = useLanguage()
  const auth = scope !== 'demo'
  const [page, setPage] = useState(0)
  const metrics = useQuery(resultPart(scope, runId, 'metrics', signal => api.metrics(runId, signal, auth)))
  const equity = useQuery(resultPart(scope, runId, 'equity', signal => api.equity(runId, signal, auth)))
  const trades = useQuery(resultPart(scope, runId, 'trades', signal => api.trades(runId, page * pageSize, pageSize, signal, auth), [page * pageSize, pageSize]))
  const [lastTotal, setLastTotal] = useState<number>()
  const total = trades.data?.total ?? lastTotal

  function goToPage(next: number) {
    setLastTotal(total)
    setPage(next)
  }

  return (
    <>
      <section className="result-metrics" aria-labelledby="metrics-title">
        <h2 id="metrics-title">{t("策略表现")}</h2>
        {metrics.isPending && <Loading>{t("正在读取指标…")}</Loading>}
        {metrics.isError && <Feedback error={metrics.error} retry={() => void metrics.refetch()} />}
        {metrics.data && (
          <dl className="metrics">
            <div className="primary-metric"><dt>{t("净收益率")}</dt><dd className={Number(metrics.data.net_return) > 0 ? 'metric-positive' : Number(metrics.data.net_return) < 0 ? 'metric-negative' : undefined}>
              {Number(metrics.data.net_return) > 0 && '+'}{formatPercent(metrics.data.net_return)}
            </dd></div>
            <div><dt aria-describedby="drawdown-note">{t("最大回撤")}</dt><dd>{formatPercent(metrics.data.max_drawdown)}</dd></div>
            <div><dt>{t("期末净值")}</dt><dd>{formatMoney(metrics.data.final_equity)}</dd></div>
            <div><dt>{t("总费用")}</dt><dd>{formatMoney(metrics.data.total_fees)}</dd></div>
          </dl>
        )}
        <p id="drawdown-note" className="sr-only">{t("最大回撤以正值表示损失幅度。")}</p>
      </section>
      <ResultReplay scope={scope} runId={runId} testWindow={testWindow} />
      <section className="panel chart-panel" aria-labelledby="equity-title">
        <div className="panel-heading"><TrendingUp size={18} aria-hidden="true" /><h2 id="equity-title">{t("净值曲线")}</h2></div>
        {equity.isPending && <Loading>{t("正在读取净值…")}</Loading>}
        {equity.isError && <Feedback error={equity.error} retry={() => void equity.refetch()} />}
        {equity.data && (equity.data.length ? <EquityRange points={equity.data} /> : <p className="empty">{t("本次验证暂无净值记录。")}</p>)}
      </section>
      <section className="panel trade-panel" aria-labelledby="trades-title">
        <div className="panel-heading">
          <h2 id="trades-title">{t("成交明细")}</h2>{total !== undefined && <p>{t("共")} {formatInteger(total)} {t("笔")}</p>}
        </div>
        {trades.isPending && <Loading>{t("正在读取第")} {page + 1} {t("页…")}</Loading>}
        {trades.isError && <Feedback error={trades.error} retry={() => void trades.refetch()} />}
        {trades.data?.total === 0 && <p className="empty">{t("本次验证无成交。")}</p>}
        {trades.data && trades.data.total > 0 && trades.data.items.length === 0 && <p className="empty">{t("此页暂无成交。")}</p>}
        {!!trades.data?.items.length && (
          <div className="table-scroll" tabIndex={0} role="region" aria-label={t("成交明细")}>
            <table>
              <thead><tr><th scope="col">{t("交易日")}</th><th scope="col">{t("标的")}</th><th scope="col">{t("方向")}</th>
                <th scope="col" className="numeric">{t("数量")}</th><th scope="col" className="numeric">{t("价格")}</th><th scope="col" className="numeric">{t("费用")}</th></tr></thead>
              <tbody>{trades.data.items.map((trade, index) => (
                <tr key={trades.data.offset + index}>
                  <td><time dateTime={trade.trading_date}>{trade.trading_date}</time></td>
                  <td><code>{trade.asset_id}</code></td><td>{trade.source === 'RISK_CONTROL' ? t('系统强平') : trade.side === 'BUY' ? t("买入") : t("卖出")}</td>
                  <td className="numeric">{formatInteger(trade.shares)}</td>
                  <td className="numeric">{formatMoney(trade.price)}</td>
                  <td className="numeric">{formatMoney(trade.fee)}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
        {(page > 0 || (total ?? 0) > pageSize) && (
          <nav className="pagination" aria-label={t("成交分页")}>
            <button className="button secondary" aria-disabled={page === 0} onClick={() => { if (page > 0) goToPage(page - 1) }}>{t("上一页")}</button>
            <span aria-live="polite">{t("第")} {page + 1} / {Math.max(1, Math.ceil((total ?? 0) / pageSize))} {t("页")}</span>
            <button className="button secondary" aria-disabled={(page + 1) * pageSize >= (total ?? 0)}
              onClick={() => { if ((page + 1) * pageSize < (total ?? 0)) goToPage(page + 1) }}>{t("下一页")}</button>
          </nav>
        )}
      </section>
    </>
  )
}

function EquityRange({ points }: { points: Result['equity'] }) {
  const { t } = useLanguage()
  const first = points[0].trading_date
  const last = points[points.length - 1].trading_date
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const [showAll, setShowAll] = useState(false)
  const selected = points.filter(point => point.trading_date >= (start || first) && point.trading_date <= (end || last))
  const rows = showAll ? points : selected

  return (
    <>
      <div className="chart-controls">
        <label>{t("开始日期")}<input type="date" value={start || first} min={first} max={end || last} onChange={event => setStart(event.target.value)} /></label>
        <label>{t("结束日期")}<input type="date" value={end || last} min={start || first} max={last} onChange={event => setEnd(event.target.value)} /></label>
        <button className="button secondary" type="button" onClick={() => { setStart(''); setEnd('') }}>{t("重置区间")}</button>
      </div>
      <p className="muted">{t("当前图表区间")} {start || first} {t("至")} {end || last} · {selected.length} {t("个交易日")}</p>
      {selected.length ? <Suspense fallback={<Loading>{t("正在加载净值曲线…")}</Loading>}><EquityChart points={selected} /></Suspense>
        : <p className="empty">{t("此区间暂无净值记录。")}</p>}
      <details>
        <summary>{t("查看净值数值表")}</summary>
        <label className="inline-check"><input type="checkbox" checked={showAll} onChange={event => setShowAll(event.target.checked)} />{t("显示完整已加载序列")}</label>
        <div className="table-scroll" role="region" aria-label={t("逐日净值")} tabIndex={0}>
          <table>
            <thead><tr><th scope="col">{t("交易日")}</th><th scope="col" className="numeric">{t("净值")}</th></tr></thead>
            <tbody>{rows.map(point => (
              <tr key={point.trading_date}><td>{point.trading_date}</td><td className="numeric">{formatMoney(point.equity)}</td></tr>
            ))}</tbody>
          </table>
        </div>
      </details>
    </>
  )
}

function RunDiagnostics({ scope, run }: { scope: string; run: Run }) {
  const { t } = useLanguage()
  const [expanded, setExpanded] = useState(false)
  const [offset, setOffset] = useState(0)
  const auth = scope !== 'demo'
  const attempts = useQuery({
    queryKey: ['participant', scope, 'runs', run.id, 'attempts', run.status],
    queryFn: ({ signal }) => api.attempts(run.id, signal, auth), enabled: expanded,
    refetchInterval: expanded && isPending(run) ? 5000 : false,
  })
  const shortfalls = useQuery({ ...resultPart(scope, run.id, 'order-shortfalls', signal =>
    api.shortfalls(run.id, offset, signal, auth), [offset]), enabled: expanded && run.status === 'SUCCEEDED' })
  return <details onToggle={e => setExpanded(e.currentTarget.open)}><summary>{t("执行记录与下载")}</summary>
    <div className="row-actions"><a className="text-link" href={`/api/v1/runs/${run.id}/logs`} download>{t("下载执行日志")}</a>
      {run.status === 'SUCCEEDED' && <a className="text-link" href={`/api/v1/runs/${run.id}/result/download`} download>{t("下载完整结果")}</a>}</div>
    {attempts.isFetching && <Loading>{t("正在读取尝试记录…")}</Loading>}
    {attempts.error && <Feedback error={attempts.error} retry={() => void attempts.refetch()} />}
    {attempts.data?.map(a => <p key={a.number}>{t("尝试")} {a.number} · {a.status} {a.error && t(a.error.message)}</p>)}
    {shortfalls.error && <Feedback error={shortfalls.error} retry={() => void shortfalls.refetch()} />}
    {shortfalls.data && <><h3>{t("未成交委托")}</h3>
      {shortfalls.data.length === 0 && <p className="muted">{t("当前页没有记录。")}</p>}
      {shortfalls.data.map((v, i) => <p key={i}>{v.trading_date} · {v.asset_id} · {v.shares} {t("股 ·")} {v.reason}</p>)}
      {(offset > 0 || shortfalls.data.length === 50) && <div className="row-actions">
        <button className="button" disabled={!offset} onClick={() => setOffset(offset - 50)}>{t("上一页")}</button>
        <button className="button" disabled={shortfalls.data.length < 50} onClick={() => setOffset(offset + 50)}>{t("下一页")}</button></div>}
    </>}
  </details>
}
