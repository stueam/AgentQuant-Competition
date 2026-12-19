import { useLanguage } from '../i18n'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { Link, useOutletContext } from 'react-router-dom'
import { api, ApiError } from '../api'
import type { Submission } from '../api'
import { formatTime } from '../format'
import { runQuery, submissionsQuery } from '../queries'
import type { ValidationAccess } from '../session'
import { readLocal, validationStorageKey } from '../storage'
import { Feedback, Loading } from '../ui'
import { useCompetition } from './competition-status'
import { versionLabel } from './workspace'

export default function FinalSubmission() {
  const { t } = useLanguage()
  const { scope, csrf, captain } = useOutletContext<ValidationAccess>()
  const competition = useCompetition()
  const client = useQueryClient()
  const key = ['participant', scope, 'final-selection']
  const selection = useQuery({
    queryKey: key,
    queryFn: async ({ signal }) => {
      try { return await api.selection(signal) }
      catch (error) {
        if (error instanceof ApiError && error.code === 'SELECTION_NOT_FOUND') return null
        throw error
      }
    },
  })
  const submissions = useQuery(submissionsQuery(scope))
  const [candidateId, setCandidateId] = useState('')
  const candidate = submissions.data?.find(item => item.id === candidateId)
  const current = submissions.data?.find(item => item.id === selection.data?.submission_id)
  const phase = competition.state?.phase
  const cutoff = !!phase && phase !== 'validation' && phase !== 'unconfigured'
  const receipt = useQuery({
    queryKey: ['participant', scope, 'freeze-receipt', phase],
    enabled: cutoff,
    queryFn: async ({ signal }) => {
      try { return await api.receipt(signal) }
      catch (error) {
        if (error instanceof ApiError && error.code === 'FREEZE_RECEIPT_NOT_FOUND') return null
        throw error
      }
    },
  })
  const recent = candidate && readLocal(validationStorageKey(scope, `recent.${candidate.id}`))
  const run = useQuery({ ...runQuery(scope, recent || ''), enabled: !!recent })
  const success = run.data?.status === 'SUCCEEDED' && run.data.submission_id === candidateId ? run.data : undefined
  const dialog = useRef<HTMLDialogElement>(null)
  const opener = useRef<HTMLButtonElement>(null)
  const [acknowledgedRevision, setAcknowledgedRevision] = useState<number>()
  const revision = selection.data?.revision ?? 0
  const save = useMutation({
    mutationFn: (confirmedRevision: number) => api.choose({ submission_id: candidateId, revision: confirmedRevision }, csrf!),
    onSuccess: (value) => {
      client.setQueryData(key, value)
      dialog.current?.close()
    },
    onError: async (error) => {
      if (error instanceof ApiError && error.code === 'VALIDATION_CLOSED') {
        await competition.query.refetch()
      } else {
        await selection.refetch()
      }
    },
  })
  const canConfirm = competition.open && captain && csrf && candidate && candidate.id !== selection.data?.submission_id && selection.isSuccess && !selection.isFetching && !save.isPending
  const changed = acknowledgedRevision !== undefined && acknowledgedRevision !== revision

  const confirmLabel = changed ? t("核对最新版本") : t("确认写入")
  return (
    <>
      <header className="page-heading">
        <Link to="/" className="text-link">{t("返回策略验证")}</Link>
        <h1>{t("最终提交与回执")}</h1>
      </header>
      {competition.query.error && <Feedback error={competition.query.error} retry={() => { competition.query.refetch() }} />}
      <div className={captain && (!cutoff || candidate) ? 'workspace-grid' : 'read-only-selection'}>
      <section className="panel">
        <h2>{t("当前生效版本")}</h2>
        {competition.state?.settings && <p className="muted">{t("验证截止 · 北京时间")} · {formatTime(competition.state.settings.validation_deadline)}</p>}
        {selection.isPending && <Loading>{t("正在读取最终选择…")}</Loading>}
        {selection.isError && <Feedback error={selection.error} retry={() => { selection.refetch() }} />}
        {selection.isSuccess && <p><Version item={current} fallback={selection.data?.submission_id} />{selection.data && <> {t("· 修订")} {revision}</>}</p>}
        {save.isSuccess && <output className="success-message">{t("最终版本已更新。")}</output>}
        {!captain && !cutoff && <p className="muted">{t("由队长确认最终版本。")}</p>}
      </section>
      {captain && (!cutoff || candidate) && <section className="panel final-panel">
        <h2>{t("待确认版本")}</h2>
        {submissions.isError && <Feedback error={submissions.error} retry={() => { submissions.refetch() }} />}
        <label htmlFor="final-candidate">{t("提交版本")}</label>
        <select id="final-candidate" value={candidateId} onChange={event => { setCandidateId(event.target.value); save.reset() }} disabled={!captain || !competition.open}>
          <option value="">{t("选择版本")}</option>
          {submissions.data?.map(item => <option key={item.id} value={item.id}>
            {item.name} · {versionLabel(item)}{item.source.kind === 'archive' ? ' · ZIP' : ''}
          </option>)}
        </select>
        {candidate && <p className="muted">{success ? t("已验证 · 数据 {0} · 规则 {1}", success.dataset_id, success.rules_version) : t("成功验证记录暂不可核实。")}</p>}
        <button ref={opener} type="button" className="button primary" aria-disabled={!canConfirm}
          onClick={() => {
            if (!canConfirm) return
            save.reset()
            setAcknowledgedRevision(revision)
            dialog.current?.showModal()
          }}>{t("确认最终版本")}</button>
      </section>}
      </div>
      {cutoff && (
        <section className="panel final-panel">
          <h2>{t("冻结回执")}</h2>
          {receipt.isPending && <Loading>{t("正在读取回执…")}</Loading>}
          {receipt.isError && <Feedback error={receipt.error} retry={() => { receipt.refetch() }} />}
          {receipt.data === null && <p className="empty">{phase === 'awaiting_freeze' ? t("等待冻结") : t("本队无冻结记录")}</p>}
          {receipt.data && <dl className="metadata">
            <div><dt>{t("冻结版本")}</dt><dd><Version item={submissions.data?.find(item => item.id === receipt.data?.submission_id)} fallback={receipt.data.submission_id} /></dd></div>
            <div><dt>{t("提交 ID")}</dt><dd><code>{receipt.data.submission_id}</code></dd></div>
            {receipt.data.archive && <div><dt>SHA-256</dt><dd><code>{receipt.data.archive.artifact_sha256}</code></dd></div>}
            <div><dt>{t("规则版本")}</dt><dd><code>{receipt.data.rules_version}</code></dd></div>
            <div><dt>{t("冻结时间（北京时间）")}</dt><dd>{formatTime(receipt.data.frozen_at)}</dd></div>
          </dl>}
        </section>
      )}
      {captain && <dialog ref={dialog} aria-labelledby="confirm-final-title" onClose={() => opener.current?.focus()}
        onCancel={event => { if (save.isPending) event.preventDefault() }}>
        <h2 id="confirm-final-title">{t("确认最终版本")}</h2>
        <p><Version item={current} fallback={selection.data?.submission_id} /> → <Version item={candidate} /></p>
        {competition.state?.settings && <p>{t("截止")} {formatTime(competition.state.settings.validation_deadline)}{t("（北京时间）")}</p>}
        {!competition.open && <output>{t("当前阶段无法更改最终版本。")}</output>}
        {save.isError && <Feedback error={save.error} />}
        {changed && <output>{t("生效版本已更新。请核对后重新确认。")}</output>}
        <div className="row-actions">
          <form method="dialog"><button autoFocus className="button secondary" disabled={save.isPending}>{t("取消")}</button></form>
          <button type="button" className="button primary" aria-disabled={!canConfirm}
            onClick={() => {
              if (!canConfirm) return
              if (changed) { setAcknowledgedRevision(revision); save.reset(); return }
              save.mutate(acknowledgedRevision ?? revision)
            }}>{save.isPending ? t("正在确认…") : confirmLabel}</button>
        </div>
      </dialog>}
    </>
  )
}

function Version({ item, fallback }: Readonly<{ item?: Submission; fallback?: string }>) {
  const { t } = useLanguage()
  if (item) return <><strong>{item.name} · {versionLabel(item)}</strong>{item.artifact_sha256 && <span className="digest">SHA-256 <code>{item.artifact_sha256}</code></span>}</>
  return fallback ? <code>{fallback}</code> : <>{t("尚未选择")}</>
}
