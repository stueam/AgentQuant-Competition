import { useLanguage } from '../i18n'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { UploadCloud, X } from 'lucide-react'
import { useLayoutEffect, useRef, useState } from 'react'
import { useNavigate, useOutletContext } from 'react-router-dom'
import { api, ApiError } from '../api'
import type { ValidationAccess } from '../session'
import type { Submission } from '../api'
import { readLocal, validationStorageKey, writeLocal } from '../storage'
import { DownloadLink } from './download-link'
import { Feedback } from '../ui'
import { useCompetition } from './competition-status'
const financingTemplate = new URL('../../../../entrants/agentquant-manual-financing-v1.zip?no-inline', import.meta.url).href

export default function StrategyUpload() {
  const navigate = useNavigate()
  const { scope } = useOutletContext<ValidationAccess>()
  return <UploadDialog onClose={selected => navigate('/', { replace: true, state: { selected, scope } })} />
}

export function UploadDialog({ onClose }: Readonly<{ onClose: (selected?: Submission) => void }>) {
  const { t } = useLanguage()
  const { scope, csrf } = useOutletContext<ValidationAccess>()
  const competition = useCompetition()
  const dialog = useRef<HTMLDialogElement>(null)
  useLayoutEffect(() => { dialog.current?.showModal() }, [])
  const client = useQueryClient()
  const storage = validationStorageKey(scope, 'zip-registration')
  const [ticket, setTicket] = useState(() => readLocal(storage))
  const ticketParts = ticket?.split(':')
  const id = ticketParts?.[0]
  const confirmation = ticketParts?.[1]
  const status = useQuery({
    queryKey: ['participant', scope, 'upload', id],
    queryFn: () => api.upload(id!), enabled: !!id,
  })
  const fileInput = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File>()
  const [name, setName] = useState('')
  const [issue, setIssue] = useState('')
  const upload = status.data
  const [recover, setRecover] = useState(false)
  const transfer = useMutation({
    mutationFn: async () => {
      if (!csrf) throw new Error(t("请重新登录。"))
      let registration = id
      let token = confirmation
      if (!registration || !token) {
        if (!file) throw new Error(t("请选择 ZIP 文件。"))
        const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', await file.arrayBuffer()))
        const sha256 = Array.from(hash, value => value.toString(16).padStart(2, '0')).join('')
        const entry = await api.registerUpload({ size_bytes: file.size, sha256 }, csrf)
        registration = entry.id
        token = crypto.randomUUID()
        const next = registration + ':' + token
        writeLocal(storage, next)
        setTicket(next)
      }
      let state = await api.upload(registration)
      if (state.status === 'PENDING') {
        if (!file) throw new Error(t("请选择与原登记相同的 ZIP 文件。"))
        if (!competition.open) throw new Error(t("上传已截止。此登记尚未写入文件。"))
        await api.putUpload(state.id, file, csrf)
        state = await api.upload(state.id)
      }
      if (state.status !== 'READY') state = await api.completeUpload(state.id, token, csrf)
      return state
    },
    onSuccess: state => { client.setQueryData(['participant', scope, 'upload', state.id], state); setRecover(false) },
    onError: error => {
      setRecover(true)
      if (error instanceof ApiError && error.code === 'VALIDATION_CLOSED') competition.query.refetch()
    },
  })
  const save = useMutation({
    mutationFn: () => api.submit({ name: name.trim(), source: { kind: 'archive', upload_id: upload!.id } }, csrf),
    onSuccess: () => {
      writeLocal(storage, null)
      return client.invalidateQueries({ queryKey: ['participant', scope, 'submissions'] })
    },
    onError: error => {
      if (error instanceof ApiError && error.code === 'VALIDATION_CLOSED') competition.query.refetch()
    },
  })

  function pick(next?: File) {
    if (transfer.isPending || save.isPending) return
    if (next && (!next.name.toLowerCase().endsWith('.zip') || !next.size || next.size > 2 * 1024 * 1024)) {
      setIssue("请选择不超过 2 MiB 的非空 ZIP 文件。")
      return
    }
    setIssue('')
    setFile(next)
    setRecover(false)
    transfer.reset()
    save.reset()
    if (!next && fileInput.current) fileInput.current.value = ''
  }

  const transferLabel = recover || id ? t("核实或继续上传") : t("上传并校验")
  return (
    <dialog className="upload-dialog" ref={dialog} aria-labelledby="upload-title"
      onCancel={event => { event.preventDefault(); if (!transfer.isPending && !save.isPending) onClose(save.data) }}>
      <header className="dialog-heading"><h2 id="upload-title">{t("上传策略 ZIP")}</h2>
        <button type="button" className="pref-button" aria-label={t("关闭")} disabled={transfer.isPending || save.isPending} onClick={() => onClose(save.data)}><X size={18} /></button></header>
      {competition.query.error && <Feedback error={competition.query.error} retry={() => { competition.query.refetch() }} />}
      {competition.state && !competition.open && <output>{t("验证提交已截止")}</output>}
      <section className="submission-form upload-form" onDragOver={event => event.preventDefault()}
        onDrop={event => { event.preventDefault(); pick(event.dataTransfer.files[0]) }}>
        <p>{t("ZIP 根目录放置 manifest.json 和入口文件。压缩包最多 2 MiB，解压最多 16 MiB、128 项。")}</p>
        <p><a className="text-link" href={financingTemplate} download="agentquant-manual-financing-v1.zip">{t('下载自主融资策略模板')}</a></p>
        <p className="muted">{t('可在策略中按交易日指定借款、部分还款或全部还款；指令在下一交易日开盘执行，系统风控优先。')}</p>
        <label className="drop-target" htmlFor="strategy-zip"><UploadCloud size={30} />{t("选择或拖入 ZIP")}</label>
        <input ref={fileInput} id="strategy-zip" type="file" accept=".zip,application/zip" disabled={transfer.isPending || save.isPending}
          onChange={event => pick(event.target.files?.[0])} />
        {issue && <p className="feedback" role="alert">{t(issue)}</p>}
        {file && <p>{file.name} · {file.size} {t("字节")}</p>}
        {status.isError && <Feedback error={status.error} retry={() => { status.refetch() }} />}
        {id && <div className="row-actions"><span>{t("服务端登记")}</span><code>{id}</code>
          <button type="button" className="button" disabled={transfer.isPending || save.isPending} onClick={() => {
            writeLocal(storage, null); setTicket(null); pick()
          }}>{t("开始另一份上传")}</button></div>}
        {upload && <p>{({ READY: t("结构校验通过"), UPLOADED: t("文件已写入，等待确认"), PENDING: t("等待写入文件") })[upload.status]}<br /><code>{upload.sha256}</code></p>}
        {upload?.status === 'READY' && csrf && <DownloadLink kind="strategy" id={upload.id} csrf={csrf} />}
        {transfer.isError && <Feedback error={transfer.error} />}
        {recover && !id && <p className="muted">{t("原登记结果无法核实。再次操作会请求新登记。")}</p>}
        <div className="row-actions">
          <button type="button" className="button primary" disabled={(!file && !id) || transfer.isPending || upload?.status === 'READY'
            || (!competition.open && !id)} onClick={() => transfer.mutate()}>
            {transfer.isPending ? t("正在上传与校验…") : transferLabel}
          </button>
          {file && <button type="button" className="button secondary" disabled={transfer.isPending || save.isPending} onClick={() => pick()}> {t("清除本地文件")} </button>}
        </div>
        {upload?.status === 'READY' && (
          <form className="submission-form" onSubmit={event => {
            event.preventDefault()
            if (competition.open && name.trim() && !save.isPending && !save.isSuccess) save.mutate()
          }}>
            <label htmlFor="zip-name">{t("提交名称")}</label>
            <input id="zip-name" value={name} onChange={event => setName(event.target.value)} maxLength={80} required />
            {save.isError && <Feedback error={save.error} />}
            {save.isError && <button type="button" className="text-link" onClick={() => onClose()}>{t("核对提交历史")}</button>}
            <button className="button primary" disabled={!competition.open || !name.trim() || save.isPending || save.isSuccess}>{t("保存 ZIP 版本")}</button>
            {save.data && <output>{t("已保存 v")}{save.data.version} · <button type="button" className="text-link" onClick={() => onClose(save.data)}>{t("前往策略验证")}</button></output>}
          </form>
        )}
      </section>
    </dialog>
  )
}
