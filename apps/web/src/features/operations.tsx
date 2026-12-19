import { useLanguage } from '../i18n'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useOutletContext } from 'react-router-dom'
import { api } from '../api'
import type { Identity } from '../api'
import { formatTime } from '../format'
import { Feedback, Loading } from '../ui'

export function Operations() {
  const { t } = useLanguage()
  const { id } = useOutletContext<Identity>()
  const [cursors, setCursors] = useState([0])
  const cursor = cursors[cursors.length - 1]
  const status = useQuery({ queryKey: ['admin', id, 'operations'], queryFn: ({ signal }) => api.operations(signal), refetchInterval: 15000 })
  const audit = useQuery({ queryKey: ['admin', id, 'audit', cursor], queryFn: ({ signal }) => api.audit(cursor, signal) })
  const data = status.data
  return <><header className="page-heading"><h1>{t("运行监控")}</h1></header>
    {status.isPending && <Loading>{t("正在读取队列…")}</Loading>}
    {status.error && <Feedback error={status.error} retry={() => { status.refetch() }} />}
    {data && <dl className="metrics">{[[t("排队中"), data.queued], [t("运行中"), data.running], [t("已完成"), data.succeeded], [t("已失败"), data.failed]].map(([name, count]) =>
      <div key={name}><dt>{name}</dt><dd>{count}</dd></div>)}</dl>}
    <div className="workspace-grid"><section className="panel"><h2>{t("审计记录")}</h2>
      {audit.isPending && <Loading>{t("正在读取审计记录…")}</Loading>}{audit.error && <Feedback error={audit.error} retry={() => { audit.refetch() }} />}
      {audit.data?.length === 0 && <p className="empty">{t("当前页没有审计记录。")}</p>}
      {audit.data?.map(e => <details key={e.id}><summary>{e.action} · {formatTime(e.created_at)}</summary>
        <dl className="metadata"><div><dt>{t("操作人")}</dt><dd>{e.actor_id}</dd></div><div><dt>{t("资源")}</dt><dd>{e.resource_id}</dd></div></dl><code>{e.detail}</code></details>)}
      {(cursors.length > 1 || audit.data?.length === 20) && <div className="pagination"><button className="button" disabled={cursors.length === 1} onClick={() => setCursors(cursors.slice(0,-1))}>{t("上一页")}</button>
        <button className="button" disabled={audit.data?.length !== 20} onClick={() => setCursors([...cursors, audit.data![19].id])}>{t("下一页")}</button></div>}
    </section><div className="grid gap-5">
      {data && <section className="panel"><h2>{t("执行环境")}</h2><dl className="metadata">
        <div><dt>{t("在线执行器")}</dt><dd>{data.workers.filter(w => w.online).length} / {data.workers.length}</dd></div>
        <div><dt>{t("最早排队")}</dt><dd>{Math.round(data.oldest_queued_seconds ?? 0)} {t("秒")}</dd></div>
        <div><dt>{t("迟到的数据批次")}</dt><dd>{data.late_data_batches}</dd></div>
        <div><dt>{t("可用存储")}</dt><dd>{(data.database_volume.available_bytes / 2 ** 30).toFixed(1)} GiB</dd></div></dl></section>}
    </div></div></>
}
