import { useLanguage } from '../i18n'
import { useQuery } from '@tanstack/react-query'
import { FlaskConical } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { Competition } from '../api'
import { competitionQuery } from '../queries'
import { Feedback } from '../ui'

const phases: Record<Competition['phase'], string> = {
  unconfigured: '赛程待公布',
  validation: '验证开放',
  awaiting_freeze: '等待冻结',
  frozen: '已冻结',
  official_ready: '正式数据就绪',
  evaluating: '正式评测中',
  published: '榜单已发布',
}

export function useCompetition(enabled = true) {
  const query = useQuery({ ...competitionQuery, enabled })
  const snapshot = query.data
  const [crossed, setCrossed] = useState<typeof snapshot>()
  const { refetch } = query
  useEffect(() => {
    const deadline = snapshot?.state.settings?.validation_deadline
    if (!enabled || !deadline || snapshot.state.phase !== 'validation' || query.isError) return
    const remaining = Date.parse(deadline) - Date.parse(snapshot.state.server_time)
      - (performance.now() - snapshot.receivedAt)
    const timer = window.setTimeout(() => {
      if (remaining > 2_147_000_000) { refetch(); return }
      setCrossed(snapshot)
      refetch()
    }, Math.min(2_147_000_000, Math.max(0, remaining)))
    return () => window.clearTimeout(timer)
  }, [enabled, snapshot, query.isError, refetch])
  const state = snapshot?.state
  const deadline = state?.settings?.validation_deadline
  const beforeDeadline = !deadline || (snapshot
    && Date.parse(state.server_time) + performance.now() - snapshot.receivedAt < Date.parse(deadline))
  const open = !enabled || (!query.isError && snapshot !== crossed && !!beforeDeadline
    && (state?.phase === 'validation' || state?.phase === 'unconfigured'))
  return { query, state, open }
}

export function CompetitionStatus({ competition, demo }: Readonly<{ competition: ReturnType<typeof useCompetition>; demo?: boolean }>) {
  const { t } = useLanguage()
  const { state, query, open } = competition
  if (demo) return <p className="demo-context"><FlaskConical size={15} aria-hidden="true" />{t("匿名演示")}</p>
  return <>
    {state && <span className="phase-badge"><span className="status-dot" />{t(phases[state.phase])}</span>}
    {state?.phase === 'validation' && !open && !query.isError && <p role="status">{t("正在核实截止状态")}</p>}
    {query.isError && <Feedback error={query.error} retry={() => { query.refetch() }} />}
  </>
}
