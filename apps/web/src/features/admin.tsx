import { textField } from '../form-data'
import { useLanguage } from '../i18n'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ReportAttachments } from './reports'
import { CompleteOfficialCalendar, Configuration, RegistrationInvites } from './configuration'
import { useRef, useState } from 'react'
import { Link, useNavigate, useOutletContext, useParams } from 'react-router-dom'
import { api, ApiError } from '../api'
import type { Identity, Leaderboard } from '../api'
import { formatPercent, formatTime } from '../format'
import { competitionQuery, isPending } from '../queries'
import { Feedback, Loading, ScrollTable } from '../ui'
import { CompetitionStatus, useCompetition } from './competition-status'
import { ResultReplay } from './result-replay'

export function AdminCompetition() {
  const { t } = useLanguage()
  const { csrf_token } = useOutletContext<Identity>()
  const competition = useCompetition()
  const client = useQueryClient()
  const refresh = () => client.invalidateQueries({ queryKey: competitionQuery.queryKey })
  const freeze = useMutation({ mutationFn: () => api.freeze(csrf_token), onSettled: refresh })
  const phase = competition.state?.phase
  const settings = competition.state?.settings
  const missingCalendar = settings && settings.official_dataset_id !== 'synthetic-official-v1'
    && (!settings.official_trading_dates || !settings.official_last_decision_at)
  return (
    <>
      <header className="page-heading workspace-heading"><h1>{t("赛事配置与冻结")}</h1><CompetitionStatus competition={competition} /></header>
      <section className="panel submission-form">
        {competition.state?.settings && <><h2>{t("生效配置")}</h2><dl className="metadata">
          <div><dt>{t("正式数据")}</dt><dd>{competition.state.settings.official_dataset_id}</dd></div>
          <div><dt>{t("规则版本")}</dt><dd>{competition.state.rules_version}</dd></div>
          <div><dt>{t("量化权重")}</dt><dd>{competition.state.settings.quant_weight_bps / 100}%</dd></div>
          <div><dt>{t("最大执行尝试")}</dt><dd>{competition.state.settings.max_worker_attempts}</dd></div>
          {settings?.official_input_trading_dates && <>
            <div><dt>{t('历史输入区间')}</dt><dd>{settings.official_input_trading_dates[0]} — {settings.official_input_trading_dates.at(-1)}</dd></div>
            <div><dt>{t('正式计分区间')}</dt><dd>{settings.official_first_date} — {settings.official_last_date}</dd></div>
          </>}
        </dl></>}
        {phase === 'unconfigured' && <Configuration csrf={csrf_token} refresh={refresh} />}
        {missingCalendar && <CompleteOfficialCalendar csrf={csrf_token} refresh={refresh} />}
        {phase && phase !== 'validation' && phase !== 'unconfigured' && !competition.query.isError && (
          <button className="button primary" disabled={freeze.isPending} onClick={() => {
            const message = phase === 'awaiting_freeze' ? t("确认冻结各队最终选择？") : t("确认重新读取原冻结摘要？")
            if (window.confirm(message)) freeze.mutate()
          }}>{phase === 'awaiting_freeze' ? t("执行冻结") : t("取回冻结摘要")}</button>
        )}
        {freeze.error && <Feedback error={freeze.error} />}
        {freeze.data && <output>{t("冻结")} {freeze.data.entries} {t("支队伍 ·")} {formatTime(freeze.data.frozen_at)}{t("（北京时间）")}</output>}
      </section>
      <RegistrationInvites csrf={csrf_token} />
    </>
  )
}


export function OfficialBatches() {
  const { t } = useLanguage()
  const { csrf_token } = useOutletContext<Identity>()
  const navigate = useNavigate()
  const competition = useCompetition()
  const phase = competition.state?.phase
  const canCreate = !competition.query.isError && (phase === 'official_ready' || phase === 'evaluating' || phase === 'published')
  const [batchId, setBatchId] = useState('')
  const create = useMutation({
    mutationFn: () => api.createOfficialBatch(csrf_token),
    onSuccess: batch => navigate(`/admin/official-runs/${batch.id}`),
  })
  return (
    <>
      <header className="page-heading"><h1>{t("正式批次")}</h1></header>
      <div className="workspace-grid"><section className="panel submission-form"><h2>{t("查询批次")}</h2>
        <form className="submission-form" onSubmit={event => {
          event.preventDefault()
          if (batchId.trim()) navigate(`/admin/official-runs/${encodeURIComponent(batchId.trim())}`)
        }}>
          <label>{t("批次 ID")}<input required value={batchId} onChange={event => setBatchId(event.target.value)} /></label>
          <button className="button secondary">{t("打开已知批次")}</button>
        </form>
      </section><section className="panel submission-form"><h2>{t("创建或恢复")}</h2>
        {competition.query.isError && <Feedback error={competition.query.error} retry={() => { competition.query.refetch() }} />}
        {phase && <p className="muted">{canCreate ? t("恢复已有的初始批次。首次执行时，将按冻结记录创建正式任务。") : t("冻结完成且正式数据就绪后可创建批次。")}</p>}
        {canCreate && <button className="button primary" disabled={create.isPending}
          onClick={() => { if (window.confirm(t("取回已有批次。若没有批次且条件满足，此操作会立即创建一个正式批次。"))) create.mutate() }}> {t("创建或恢复正式批次")} </button>}
        {create.error && <Feedback error={create.error} />}
      </section></div>
    </>
  )
}

export function OfficialBatch() {
  const { t } = useLanguage()
  const { id, csrf_token } = useOutletContext<Identity>()
  const { batchId = '' } = useParams()
  const competition = useCompetition()
  const batch = useQuery({
    queryKey: ['admin', id, 'track-2', 'batch', batchId],
    queryFn: ({ signal }) => api.officialBatch(batchId, signal),
    refetchInterval: ({ state }) => !state.error && state.data?.runs.some(item => isPending(item.run)) ? 5000 : false,
  })
  const [resultId, setResultId] = useState('')
  const result = useQuery({
    queryKey: ['admin', id, 'track-2', 'run-result', resultId],
    queryFn: ({ signal }) => api.officialResult(resultId, signal),
    enabled: !!resultId,
  })
  const retry = useMutation({
    mutationFn: ({ runId, reason }: { runId: string; reason: string }) => api.retryOfficialRun(runId, reason, csrf_token),
    onSettled: () => batch.refetch(),
  })
  const exclude = useMutation({
    mutationFn: ({ runId, reason, failed }: { runId: string; reason: string; failed: boolean }) =>
      api.excludeRun(runId, { reason, status: failed ? 'OFFICIAL_RUN_FAILED' : 'REPORT_MISSING' }, csrf_token),
  })
  const navigate = useNavigate()
  const correction = useMutation({
    mutationFn: (data: { dataset_id: string; reason: string }) => api.correctBatch({ ...data, supersedes: batchId }, csrf_token),
    onSuccess: value => navigate('/admin/official-runs/' + value.id),
  })
  const runs = batch.data?.runs ?? []
  return (
    <>
      <header className="page-heading"><h1>{t("正式批次详情")}</h1></header>
      {batch.isPending && <Loading>{t("正在读取正式批次…")}</Loading>}
      {batch.isError && <Feedback error={batch.error} retry={() => { batch.refetch() }} />}
      {batch.data && <section className="panel">
        <h2>{t("批次与任务")}</h2>
        {batch.data.supersedes && <p>{t("修订自")} <Link className="text-link" to={'/admin/official-runs/' + batch.data.supersedes}>{batch.data.supersedes}</Link> · {batch.data.reason}</p>}
        <p><code>{batch.data.id}</code> · {batch.data.dataset_id}</p>
        <p><code>{batch.data.dataset_sha256}</code></p>
        {retry.error && <Feedback error={retry.error} />}
        {retry.data && <output>{t("已核实第")} {retry.data.attempt} {t("次尝试 ·")} <code>{retry.data.run.id}</code></output>}
        {exclude.error && <Feedback error={exclude.error} />}
        {exclude.data && <output>{t("已登记未排名 ·")} <code>{exclude.data.team_id}</code></output>}
        <ScrollTable label={t("正式尝试")}>
          <table><thead><tr><th>{t("队伍 ID")}</th><th>{t("尝试")}</th><th>{t("状态")}</th><th>{t("操作")}</th></tr></thead>
            <tbody>{runs.map(item => {
              const latest = !runs.some(other => other.team_id === item.team_id && other.attempt > item.attempt)
              const failed = item.run.status === 'FAILED'
              const done = item.run.status === 'SUCCEEDED'
              const writable = latest && competition.state?.phase === 'evaluating' && !competition.query.isError
              return <tr key={item.run.id}>
                <th scope="row"><code>{item.team_id}</code></th><td>{item.attempt}{latest ? t(" · 最新") : t(" · 历史")}</td>
                <td>{item.run.status}{failed && item.run.error && <> · {t(item.run.error.message)}</>}</td>
                <td><div className="row-actions">
                  {done && <button className="button secondary" onClick={() => setResultId(item.run.id)}>{t("查看结果")}</button>}
                  {writable && failed && <button className="button secondary" disabled={retry.isPending} onClick={() => {
                    const reason = window.prompt(t("填写重跑原因"))
                    if (reason?.trim()) retry.mutate({ runId: item.run.id, reason: reason.trim() })
                  }}>{t("重跑")}</button>}
                  {writable && (done || failed) && <button className="button secondary" disabled={exclude.isPending} onClick={() => {
                    const reason = window.prompt(failed ? t("填写正式任务失败的处置理由") : t("核对报告列表后填写确认缺交的理由"))
                    if (reason?.trim()) exclude.mutate({ runId: item.run.id, reason: reason.trim(), failed })
                  }}>{failed ? t("确认评测失败") : t("确认缺交")}</button>}
                </div></td>
              </tr>
            })}</tbody>
          </table>
        </ScrollTable>
        <details><summary>{t("修订正式数据")}</summary><form className="submission-form" onSubmit={e => {
          e.preventDefault()
          const form = new FormData(e.currentTarget)
          const dataset_id = textField(form, 'dataset').trim()
          const reason = textField(form, 'reason').trim()
          if (dataset_id && reason && window.confirm(t("为该批次创建正式数据修订？"))) correction.mutate({ dataset_id, reason })
        }}>
          <label>{t("新正式数据版本")}<input name="dataset" required /></label><label>{t("修订原因")}<input name="reason" required maxLength={500} /></label>
          <button className="button" disabled={correction.isPending}>{t("创建修订批次")}</button>
          {correction.error && <Feedback error={correction.error} />}</form></details>
        {retry.error && retry.variables && <button className="button secondary" onClick={() => {
          if (retry.variables) retry.mutate(retry.variables)
        }}>{t("核实原重跑请求")}</button>}
        {resultId && <section>
          <h2>{t("正式结果")}</h2><p><code>{resultId}</code></p>
          {result.isPending && <Loading>{t("正在读取正式结果…")}</Loading>}
          {result.error && <Feedback error={result.error} retry={() => { result.refetch() }} />}
          {result.data && <p>{t("净收益率")} {formatPercent(result.data.metrics.net_return)} {t("· 最大回撤")} {formatPercent(result.data.metrics.max_drawdown)} · {result.data.trades.length} {t("笔成交")}</p>}
          {result.data && <ResultReplay key={resultId} scope={`admin:${id}`} runId={resultId} officialResult={result.data} />}
        </section>}
      </section>}
    </>
  )
}

export function AdminReports() {
  const { t } = useLanguage()
  const { id, csrf_token } = useOutletContext<Identity>()
  const competition = useCompetition()
  const reports = useQuery({ queryKey: ['admin', id, 'track-2', 'reports'], queryFn: ({ signal }) => api.reports(true, signal), staleTime: 15_000 })
  const [reportId, setReportId] = useState('')
  const [reviewerId, setReviewerId] = useState('')
  const report = reports.data?.find(item => item.id === reportId)
  const assign = useMutation({ mutationFn: () => api.assignReview({ report_id: reportId, reviewer_id: reviewerId.trim() }, csrf_token) })
  return (
    <>
      <header className="page-heading"><h1>{t("报告与评委分配")}</h1></header>
      <section className="panel assignment-panel">
        {reports.isPending && <Loading>{t("正在读取报告…")}</Loading>}
        {reports.error && <Feedback error={reports.error} retry={() => { reports.refetch() }} />}
        {reports.data?.length === 0 && <p className="empty">{t("暂无报告。")}</p>}
        {!!reports.data?.length && <form className="submission-form" onSubmit={event => {
          event.preventDefault()
          if (report && competition.state && competition.state.phase !== 'published' && !assign.isPending
            && window.confirm(t("分配「{0}」v{1} 给评委 {2}？", report.title, report.version, reviewerId.trim()))) assign.mutate()
        }}>
          <label>{t("报告版本")}<select required value={reportId} onChange={event => { setReportId(event.target.value); assign.reset() }}>
            <option value="">{t("选择报告")}</option>
            {reports.data?.map(item => <option key={item.id} value={item.id}>{item.title} · v{item.version} · {item.team_id}</option>)}
          </select></label>
          {report && <><div className="report-content">{report.body}</div><ReportAttachments ids={report.attachment_ids} csrf={csrf_token} /></>}
          {report && competition.state && competition.state.phase !== 'published' && !competition.query.isError && <>
            <label>{t("评委 ID")}<input required value={reviewerId} onChange={event => setReviewerId(event.target.value)} /></label>
            <button className="button primary" disabled={!reviewerId.trim() || assign.isPending}>{t("分配评委")}</button>
          </>}
          {assign.error && <Feedback error={assign.error} />}
          {assign.data && <output>{t("分配已确认 ·")} <code>{assign.data.id}</code></output>}
        </form>}
      </section>
    </>
  )
}

const blockers: Record<string, { to: string; label: string }> = {
  REVIEWS_INCOMPLETE: { to: '/admin/reports', label: '去分配评委' },
  REPORTS_INCOMPLETE: { to: '/admin/official-runs', label: '确认缺交' },
  OFFICIAL_RUNS_INCOMPLETE: { to: '/admin/official-runs', label: '查看正式批次' },
}

export function AdminLeaderboards() {
  const { t } = useLanguage()
  const { id, csrf_token } = useOutletContext<Identity>()
  const [snapshot, setSnapshot] = useState<Leaderboard>()
  const [stale, setStale] = useState(false)
  const confirmed = useRef<HTMLDialogElement>(null)
  const opener = useRef<HTMLButtonElement>(null)
  const competition = useCompetition()
  const preview = useMutation({
    mutationFn: () => api.previewLeaderboard(csrf_token),
    onSuccess: value => { setSnapshot(value); setStale(false) },
  })
  const publish = useMutation({
    mutationFn: async (recover: boolean) => {
      const id = snapshot!.id
      if (recover) {
        try { return await api.publishedVersion(id) }
        catch (error) {
          if (!(error instanceof ApiError && error.code === 'LEADERBOARD_NOT_FOUND')) throw error
        }
      }
      return api.publishLeaderboard(id, csrf_token)
    },
    onSuccess: value => { setSnapshot(value); confirmed.current?.close(); competition.query.refetch() },
    onError: error => {
      if (error instanceof ApiError && (error.code === 'LEADERBOARD_STALE' || (error.code && blockers[error.code]))) {
        setStale(true)
        confirmed.current?.close()
      }
    },
  })
  const evidence = useQuery({ queryKey: ['admin', id, 'leaderboard-evidence', snapshot?.id],
    queryFn: ({ signal }) => api.evidence(snapshot!.id, signal), enabled: !!snapshot })
  const error = publish.error ?? preview.error
  const redirect = error instanceof ApiError && error.code ? blockers[error.code] : undefined
  const published = !!snapshot?.published_at || competition.state?.phase === 'published'
  const canPreview = !published && competition.state?.phase === 'evaluating' && !competition.query.isError
  return (
    <>
      <header className="page-heading"><h1>{t("榜单预览与发布")}</h1></header>
      <section className="panel">
        {published && <Link to="/leaderboard" className="text-link">{t("查看已发布榜单")}</Link>}
        {competition.query.isError && <Feedback error={competition.query.error} retry={() => { competition.query.refetch() }} />}
        {!snapshot && !published && competition.state && <div className="panel-heading"><div><h2>{t("待生成预览")}</h2><p>{canPreview ? t("按各队最新报告、评审和正式尝试生成排名。") : t("正式批次创建后可生成榜单预览。")}</p></div></div>}
        {canPreview && <button className="button secondary" disabled={preview.isPending || publish.isPending}
          onClick={() => { publish.reset(); preview.mutate() }}>{snapshot ? t("重新生成预览") : t("生成预览")}</button>}
        {error && <Feedback error={error} />}
        {redirect && <Link to={redirect.to} className="text-link">{t(redirect.label)}</Link>}
        {stale && <output>{t("请处理阻塞后重新生成并确认预览。")}</output>}
        {snapshot && <><LeaderboardTable snapshot={snapshot} /><details><summary>{t("榜单来源")}</summary>
          {evidence.error && <Feedback error={evidence.error} retry={() => { evidence.refetch() }} />}
          {evidence.data && <><p>{t("来源指纹")} <code>{evidence.data.fingerprint}</code></p><p>{t("规则")} {evidence.data.scoring_rules.version}</p>
            <ul>{evidence.data.source_refs.map(ref => <li key={ref}><code>{ref}</code></li>)}</ul></>}</details></>}
        {!!snapshot && !published && <button ref={opener} className="button primary" disabled={stale || preview.isPending}
          onClick={() => confirmed.current?.showModal()}>{t("确认发布")}</button>}
      </section>
      <dialog ref={confirmed} onClose={() => opener.current?.focus()} onCancel={event => { if (publish.isPending) event.preventDefault() }} aria-labelledby="publish-title">
        <h2 id="publish-title">{t("确认发布榜单")}</h2><p>{t("发布后将锁定正式结果、报告与评分。")}</p><p><code>{snapshot?.id}</code></p>
        {publish.error && !stale && <Feedback error={publish.error} />}
        <div className="row-actions"><form method="dialog"><button autoFocus className="button secondary" disabled={publish.isPending}>{t("取消")}</button></form>
          <button className="button primary" disabled={publish.isPending || stale} onClick={() => publish.mutate(publish.isError)}>
            {publish.error ? t("核实或恢复发布") : t("发布榜单")}
          </button></div>
      </dialog>
    </>
  )
}

export function LeaderboardTable({ snapshot }: Readonly<{ snapshot: Leaderboard }>) {
  const { t } = useLanguage()
  return <>
    <p><code>{snapshot.id}</code> · {snapshot.published_at ? t("发布于 {0}（北京时间）", formatTime(snapshot.published_at)) : t("预览")}</p>
    <ScrollTable label={t("正式排名")}>
      <table><thead><tr><th>{t("名次")}</th><th>{t("队伍")}</th><th className="numeric">{t("总分")}</th><th className="numeric">{t("净收益率")}</th><th className="numeric">{t("量化分")}</th><th className="numeric">{t("报告分")}</th></tr></thead>
        <tbody>{snapshot.entries.map(item => <tr key={item.team_id}><td>{item.rank}</td><th scope="row">{item.team_name}</th>
          <td className="numeric">{item.total_score}</td><td className="numeric">{formatPercent(item.net_return)}</td>
          <td className="numeric">{item.quant_score}</td><td className="numeric">{item.report_score}</td></tr>)}</tbody></table>
    </ScrollTable>
    {!!snapshot.unranked?.length && <><h2>{t("未排名队伍")}</h2><ul>{snapshot.unranked.map(item =>
      <li key={item.team_id}>{item.team_name} · {item.status === 'REPORT_MISSING' ? t("缺交报告") : t("正式任务失败")}</li>)}</ul></>}
  </>
}

export function PublicLeaderboard() {
  const { t } = useLanguage()
  const { boardId } = useParams()
  const board = useQuery({
    queryKey: ['public', 'track-2', 'leaderboard', boardId ?? 'latest'],
    queryFn: async ({ signal }) => {
      try { return boardId ? await api.publishedVersion(boardId, signal) : await api.leaderboard(signal) }
      catch (error) {
        if (error instanceof ApiError && error.code === 'LEADERBOARD_UNPUBLISHED') return null
        throw error
      }
    },
    staleTime: 30_000,
    refetchInterval: ({ state }) => !boardId && !state.error ? 60_000 : false,
  })
  return <>
    <header className="page-heading"><h1>{t("正式榜单")}</h1></header>
    <section className="panel">
      {board.isPending && <Loading>{t("正在读取榜单…")}</Loading>}
      {board.error && <Feedback error={board.error} retry={() => { board.refetch() }} />}
      {board.data === null && <p className="empty">{t("榜单尚未发布。")}</p>}
      {board.data && <><LeaderboardTable snapshot={board.data} /><Link className="text-link" to={boardId ? '/leaderboard' : '/leaderboard/' + board.data.id}>{boardId ? t("查看最新榜单") : t("本次发布的固定链接")}</Link></>}
    </section>
  </>
}
