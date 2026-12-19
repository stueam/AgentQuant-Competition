import { useLanguage } from '../i18n'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useOutletContext, useParams } from 'react-router-dom'
import { api, ApiError } from '../api'
import type { Assignment, Identity, Schema } from '../api'
import { DownloadLink } from './download-link'
import { formatTime } from '../format'
import type { ValidationAccess } from '../session'
import { Feedback, Loading } from '../ui'
import { useCompetition } from './competition-status'

export function Reports() {
  const { t } = useLanguage()
  const { scope, csrf } = useOutletContext<ValidationAccess>()
  const client = useQueryClient()
  const competition = useCompetition()
  const phase = competition.state?.phase
  const frozen = phase === 'frozen' || phase === 'official_ready' || phase === 'evaluating' || phase === 'published'
  const key = ['participant', scope, 'reports']
  const reports = useQuery({ queryKey: key, queryFn: ({ signal }) => api.reports(false, signal) })
  const receipt = useQuery({
    queryKey: ['participant', scope, 'freeze-receipt', phase], enabled: frozen,
    queryFn: async ({ signal }) => {
      try { return await api.receipt(signal) }
      catch (error) {
        if (error instanceof ApiError && error.code === 'FREEZE_RECEIPT_NOT_FOUND') return null
        throw error
      }
    },
  })
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const [attachments, setAttachments] = useState<Schema['ReportAttachment'][]>([])
  const deadline = competition.state?.settings?.report_supplement_deadline ?? competition.state?.settings?.report_deadline
  const closed = !!deadline && !!competition.state && Date.parse(competition.state.server_time) >= Date.parse(deadline)
  const attach = useMutation({
    mutationFn: (file: File) => api.attachReport(file, csrf!),
    onSuccess: item => setAttachments(list => [...list, item]),
  })
  function removeAttachment(id: string) {
    setAttachments(list => list.filter(item => item.id !== id))
  }
  const deadlineNotice = closed ? t("报告窗口已截止。") : t("取得冻结回执后可提交。")
  const canSubmit = !closed && !!receipt.data && !receipt.isError && !competition.query.isError && phase !== 'published'
  const save = useMutation({
    mutationFn: () => api.submitReport({ title: title.trim(), body: body.trim(), attachment_ids: attachments.map(item => item.id) }, csrf!),
    onSuccess: () => { setTitle(''); setBody(''); setAttachments([]); attach.reset() },
    onSettled: () => client.invalidateQueries({ queryKey: key }),
  })
  return <>
    <header className="page-heading"><h1>{t("我的报告")}</h1></header>
    <div className="workspace-grid"><section className="panel">
      <h2>{t("提交新版本")}</h2>
      {competition.query.isError && <Feedback error={competition.query.error} retry={() => { competition.query.refetch() }} />}
      {receipt.isError && <Feedback error={receipt.error} retry={() => { receipt.refetch() }} />}
      {competition.query.isPending || (frozen && receipt.isPending) ? <Loading>{t("正在读取提交条件…")}</Loading> :
        !canSubmit && !competition.query.isError && !receipt.isError && <p className="muted">{phase === 'published' ? t("榜单已发布，报告已锁定。") : deadlineNotice}
          {frozen && !closed && phase !== 'published' && <Link className="text-link" to="/final-submission"> {t("查看回执")}</Link>}</p>}
      {(canSubmit || title || body || attachments.length > 0) && <form className="submission-form" onSubmit={event => {
        event.preventDefault()
        if (canSubmit && title.trim() && body.trim() && !save.isPending && !attach.isPending
          && (!save.error || window.confirm(t("请先核对历史。确认提交一个新版本？")))) save.mutate()
      }}>
        <label>{t("标题")}<input required maxLength={80} value={title} onChange={event => setTitle(event.target.value)} disabled={!canSubmit || save.isPending} /></label>
        <label>{t("正文")}<textarea required maxLength={50000} rows={8} value={body} onChange={event => setBody(event.target.value)} disabled={!canSubmit || save.isPending} /></label>
        <label>{t("添加附件（每个最多 8 MiB，最多 10 个）")}<input type="file" disabled={!canSubmit || save.isPending || attach.isPending || attachments.length >= 10}
          onChange={e => {
            const file = e.target.files?.[0]
            if (file) attach.mutate(file)
            e.target.value = ''
          }} /></label>
        {attach.isPending && <Loading>{t("正在上传附件…")}</Loading>}{attach.error && <Feedback error={attach.error} />}
        {attachments.map(item => <div key={item.id} className="row-actions">{item.name}
          <button type="button" className="button" disabled={save.isPending} onClick={() => removeAttachment(item.id)}>{t("移除")}</button></div>)}
        {save.error && <Feedback error={save.error} />}
        {save.data && <output>{t("报告 v")}{save.data.version} {t("已保存。")}</output>}
        <button className="button primary" disabled={!canSubmit || !title.trim() || !body.trim() || attach.isPending || save.isPending}>{t("提交报告")}</button>
      </form>}
    </section>
    <section className="panel final-panel">
      <h2>{t("报告历史")}</h2>
      {reports.isPending && <Loading>{t("正在读取报告…")}</Loading>}
      {reports.error && <Feedback error={reports.error} retry={() => { reports.refetch() }} />}
      {reports.data?.length === 0 && <p className="empty">{t("暂无报告。")}</p>}
      {reports.data?.map(report => <details key={report.id}>
        <summary>{report.title} · v{report.version} · {formatTime(report.created_at)}{t("（北京时间）")}</summary>
        <div className="report-content">{report.body}</div><ReportAttachments ids={report.attachment_ids} csrf={csrf!} />
      </details>)}
    </section></div>
  </>
}

export function ReportAttachments({ ids, csrf }: Readonly<{ ids?: string[]; csrf: string }>) {
  const { t } = useLanguage()
  return <>{ids?.map((id, index) => <div key={id} className="dataset-row"><span>{t("附件")} {index + 1}</span><DownloadLink id={id} kind="report_attachment" csrf={csrf} /></div>)}</>
}

function reviewLabel(review: Assignment['review']) {
  if (!review) return '待评审'
  return review.status === 'SUBMITTED' ? '已提交' : '草稿'
}

export function Reviews() {
  const { t } = useLanguage()
  const { id, csrf_token } = useOutletContext<Identity>()
  const { assignmentId } = useParams()
  const assignments = useQuery({ queryKey: ['reviewer', id, 'track-2', 'assignments'], queryFn: ({ signal }) => api.assignments(signal) })
  const current = assignments.data?.find(item => item.id === assignmentId)
  return <>
    <header className="page-heading"><h1>{assignmentId ? t("报告评分") : t("我的评审")}</h1>
      {assignmentId && <Link to="/reviews" className="text-link">{t("返回评审列表")}</Link>}</header>
    {assignments.isPending && <Loading>{t("正在读取分配…")}</Loading>}
    {assignments.error && <Feedback error={assignments.error} retry={() => { assignments.refetch() }} />}
    {current && <ReviewForm key={current.id} assignment={current} csrf={csrf_token} refresh={() => assignments.refetch()} />}
    {assignmentId && assignments.isSuccess && !current && <p className="empty">{t("该评审任务不可访问。")}</p>}
    {!assignmentId && assignments.isSuccess && <section className="panel">
      {!assignments.data.length && <p className="empty">{t("暂无评审任务。")}</p>}
      <ul className="catalog-list">{assignments.data.map(item => <li key={item.id}>
        <Link to={`/reviews/${item.id}`} className="text-link">{item.report.title} · v{item.report.version}</Link>
        <span>{t(reviewLabel(item.review))}</span>
      </li>)}</ul>
    </section>}
  </>
}

const rubric = {
  research: '研究过程', feedback: '反馈利用', effectiveness: '效果', innovation: '创新', reproducibility: '复现',
} as const
type Score = keyof typeof rubric
const criteria = Object.keys(rubric) as Score[]

function ReviewForm({ assignment, csrf, refresh }: Readonly<{ assignment: Assignment; csrf: string; refresh: () => Promise<unknown> }>) {
  const { t } = useLanguage()
  const competition = useCompetition()
  const [scores, setScores] = useState<Partial<Record<Score, string>>>(() =>
    Object.fromEntries(criteria.map(key => [key, String(assignment.review?.scores?.[key] ?? '')])))
  const [comment, setComment] = useState(assignment.review?.comment ?? '')
  const [revision, setRevision] = useState(assignment.review?.revision ?? 0)
  const complete = criteria.every(key => scores[key] !== '' && Number.isInteger(Number(scores[key]))
    && Number(scores[key]) >= 0 && Number(scores[key]) <= 100)
  const save = useMutation({
    mutationFn: (status: 'DRAFT' | 'SUBMITTED') => api.review(assignment.id, {
      status, revision, comment,
      scores: complete ? Object.fromEntries(criteria.map(key => [key, Number(scores[key])])) as Record<Score, number> : null,
    }, csrf),
    onSuccess: value => { setRevision(value.revision); return refresh() },
    onError: () => refresh(),
  })
  const locked = assignment.review?.status === 'SUBMITTED' || save.data?.status === 'SUBMITTED' || competition.state?.phase === 'published'
  const currentRevision = assignment.review?.revision ?? 0
  const conflict = currentRevision !== revision && !save.isPending
  const writable = !locked && !conflict && !save.isPending && !!competition.state && !competition.query.isError
  return <div className="workspace-grid">
    <section className="panel">
      <h2>{assignment.report.title} · v{assignment.report.version}</h2>
      <p className="muted">{t("细则版本")} {assignment.rubric_version}</p>
      <div className="report-content">{assignment.report.body}</div><ReportAttachments ids={assignment.report.attachment_ids} csrf={csrf} />
    </section>
    <section className="panel submission-form">
      <h2>{locked ? t("评分已锁定") : t("填写评分")}</h2>
      {!complete && !locked && <p className="muted">{t("填写五项评分后可保存分数或提交。评语可单独暂存。")}</p>}
      {competition.query.isError && <Feedback error={competition.query.error} retry={() => { competition.query.refetch() }} />}
      {criteria.map(key => <label key={key}>{t(rubric[key])} (0–100)
        <input type="number" min={0} max={100} step={1} value={locked ? assignment.review?.scores?.[key] ?? scores[key] ?? '' : scores[key] ?? ''}
          disabled={locked || save.isPending} onChange={event => setScores({ ...scores, [key]: event.target.value })} />
      </label>)}
      <label>{t("评语")}<textarea rows={4} maxLength={3000} value={locked ? assignment.review?.comment ?? comment : comment}
        disabled={locked || save.isPending} onChange={event => setComment(event.target.value)} /></label>
      {save.error && <Feedback error={save.error} />}
      {conflict && !locked && <>
        <output>{t("服务端评分已更新至修订")} {currentRevision}。</output>
        {assignment.review?.scores && <dl>{criteria.map(key => <div key={key}><dt>{t(rubric[key])}</dt><dd>{assignment.review?.scores?.[key]}</dd></div>)}</dl>}
        {assignment.review?.comment && <p className="report-content">{assignment.review.comment}</p>}
        <button className="button secondary" onClick={() => { setRevision(currentRevision); save.reset() }}>{t("保留输入并采用最新修订号")}</button>
      </>}
      {save.data?.status === 'DRAFT' && <output>{t("草稿已保存。")}</output>}
      {!locked && <div className="row-actions">
        <button className="button secondary" disabled={!writable} onClick={() => save.mutate('DRAFT')}>{t("保存草稿")}</button>
        <button className="button primary" disabled={!writable || !complete} onClick={() => {
          if (window.confirm(t("提交报告 v{0} 的评分？提交后锁定。", assignment.report.version))) save.mutate('SUBMITTED')
        }}>{t("提交评分")}</button>
      </div>}
    </section>
  </div>
}
