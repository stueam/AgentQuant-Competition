import { useQuery } from '@tanstack/react-query'
import { ArrowUpRight } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useOutletContext, useSearchParams } from 'react-router-dom'
import type { Submission } from '../api'
import { useLanguage } from '../i18n'
import { formatTime } from '../format'
import { isPending, runQuery, submissionsQuery } from '../queries'
import type { ValidationAccess } from '../session'
import { validationStorageKey, writeLocal } from '../storage'
import { Feedback, Loading } from '../ui'

export function rememberRun(scope: string, id: string, createdAt: string) {
  writeLocal(validationStorageKey(scope, 'history.' + id), createdAt)
}

function knownRuns(scope: string) {
  const prefix = 'agentquant.' + validationStorageKey(scope, '')
  const runs = new Map<string, string>()
  try {
    for (const key of Object.keys(localStorage)) {
      if (!key.startsWith(prefix)) continue
      const name = key.slice(prefix.length)
      const value = localStorage.getItem(key)
      if (!value) continue
      if (name.startsWith('history.')) runs.set(name.slice(8), value)
      if ((name.startsWith('recent.') || name === 'last-run') && !runs.has(value)) runs.set(value, '')
    }
  } catch { /* Private browsing may disable persistent storage. */ }
  return [...runs].sort((a, b) => b[1].localeCompare(a[1]) || b[0].localeCompare(a[0])).map(([id]) => id)
}

export default function RunHistory() {
  const { scope } = useOutletContext<ValidationAccess>()
  const { t } = useLanguage()
  const [ids, setIds] = useState(() => knownRuns(scope))
  const [params, setParams] = useSearchParams()
  const totalPages = Math.max(1, Math.ceil(ids.length / 12))
  const page = Math.min(totalPages, Math.max(1, Number.parseInt(params.get('page') ?? '', 10) || 1))
  const submissions = useQuery(submissionsQuery(scope))
  useEffect(() => {
    const refresh = () => setIds(knownRuns(scope))
    window.addEventListener('storage', refresh)
    return () => window.removeEventListener('storage', refresh)
  }, [scope])
  return <>
    <header className="page-heading"><h1>{t("验证历史")}</h1><p>{t("此浏览器记录的验证任务，状态来自评测服务。")}</p></header>
    {ids.length === 0 ? <div className="empty"><p>{t("此浏览器暂无验证记录。")}</p><Link className="text-link" to="/">{t("进入策略验证")}</Link></div> :
      <ul className="run-history-list">{ids.slice((page - 1) * 12, page * 12).map(id =>
        <HistoryRow key={id} id={id} scope={scope} submissions={submissions.data} page={page} />)}</ul>}
    {submissions.error && <Feedback error={submissions.error} retry={() => { submissions.refetch() }} />}
    {totalPages > 1 && <nav className="pagination"><button className="button" disabled={page === 1} onClick={() => setParams({ page: String(page - 1) })}>{t("上一页")}</button>
      <span>{page} / {totalPages}</span><button className="button" disabled={page >= totalPages} onClick={() => setParams({ page: String(page + 1) })}>{t("下一页")}</button></nav>}
  </>
}

function HistoryRow({ id, scope, submissions, page }: Readonly<{ id: string; scope: string; submissions?: Submission[]; page: number }>) {
  const { t } = useLanguage()
  const query = useQuery({ ...runQuery(scope, id), refetchInterval: q => !q.state.error && isPending(q.state.data) ? 3000 : false })
  const run = query.data
  const version = submissions?.find(s => s.id === run?.submission_id)
  return <li className="history-entry">
    {query.isPending && <Loading>{t("正在读取验证任务…")}</Loading>}
    {query.error && <><code>{id}</code><Feedback error={query.error} retry={() => { query.refetch() }} /></>}
    {run && <Link to={'/runs/' + id} state={{ historyPage: page }}>
      <span><strong>{version?.name ?? run.submission_id}</strong> {version?.version != null && <code>v{version.version}</code>}
        <small>{run.dataset_id} · {formatTime(run.created_at)}</small></span>
      <span className={'badge status-' + run.status.toLowerCase()}>{t(({ QUEUED: '排队中', RUNNING: '运行中', SUCCEEDED: '已完成', FAILED: '评测失败' })[run.status])}</span>
      <ArrowUpRight size={16} aria-hidden="true" />
    </Link>}
  </li>
}
