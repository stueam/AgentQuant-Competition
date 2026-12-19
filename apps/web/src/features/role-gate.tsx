import { useLanguage } from '../i18n'
import { useQuery } from '@tanstack/react-query'
import { Link, Outlet, useLocation } from 'react-router-dom'
import type { Identity } from '../api'
import { sessionQuery } from '../session'
import { Feedback, Loading } from '../ui'

export function RoleGate({ role }: Readonly<{ role: Identity['role'] }>) {
  const { t } = useLanguage()
  const session = useQuery(sessionQuery)
  const { pathname } = useLocation()
  if (session.isPending) return <Loading>{t("正在读取会话…")}</Loading>
  if (session.isError) return <Feedback error={session.error} retry={() => { session.refetch() }} />
  if (session.data.kind !== 'authenticated') {
    return <Link className="button primary" to="/login" state={{ returnTo: pathname }}>{t("前往登录")}</Link>
  }
  const identity = session.data.identity
  if (identity.role !== role) return <p className="empty">{t("当前账号无权访问此页面。")}</p>
  return <Outlet key={identity.id} context={identity} />
}
