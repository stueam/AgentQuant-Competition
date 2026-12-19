import { useLanguage } from '../i18n'
import { useQuery } from '@tanstack/react-query'
import { useRef } from 'react'
import type { ReactNode } from 'react'
import { Link, Navigate, Outlet, useLocation } from 'react-router-dom'
import { ApiError, type Identity } from '../api'
import { submissionsQuery } from '../queries'
import { homeFor, sessionQuery } from '../session'
import type { ValidationAccess } from '../session'
import type { WorkspaceState } from './workspace'
import { Feedback, Loading } from '../ui'

function requiresLogin(error: Error) {
  return error instanceof ApiError && error.code === 'LOGIN_REQUIRED'
}

export function ValidationGate() {
  const { t } = useLanguage()
  const session = useQuery(sessionQuery)
  const { pathname: returnTo } = useLocation()
  const allowsDemo = returnTo === '/' || returnTo === '/runs' || returnTo.startsWith('/runs/')
  const checkDemo = session.data?.kind === 'anonymous' && allowsDemo
  const demo = useQuery({ ...submissionsQuery('demo', 0, 1), enabled: checkDemo })

  if (session.isPending) return <Loading>{t("正在读取会话…")}</Loading>
  if (session.isError) return <Feedback error={session.error} retry={() => { session.refetch() }} />

  if (session.data.kind === 'authenticated') {
    return <ParticipantAccess identity={session.data.identity} returnTo={returnTo} />
  }

  if (checkDemo) {
    if (demo.isPending) return <Loading>{t("正在读取验证权限…")}</Loading>
    if (demo.isSuccess) {
      return <ValidationOutlet key="demo" access={{ scope: 'demo' }} />
    }
    if (!requiresLogin(demo.error)) {
      return <Feedback error={demo.error} retry={() => { demo.refetch() }} />
    }
    if (returnTo === '/') return <Navigate replace to="/competition" />
  }

  return (
    <AccessNotice title={session.data.kind === 'expired' ? t("会话已失效，请重新登录") : t("请先登录")}>
      <Link className="button primary" to="/login" state={{ returnTo }}>{t("前往登录")}</Link>
    </AccessNotice>
  )
}

function ParticipantAccess({ identity, returnTo }: Readonly<{ identity: Identity; returnTo: string }>) {
  const { id, role, team_id, csrf_token, captain } = identity
  if (role !== 'participant') {
    return <Navigate replace to={homeFor(identity)} />
  }
  if (!team_id) {
    return <Navigate replace to="/team" state={{ returnTo }} />
  }
  const access: ValidationAccess = { scope: `${id}:${team_id}`, csrf: csrf_token, captain }
  return <ValidationOutlet key={access.scope} access={access} />
}

export type ValidationContext = ValidationAccess & { workspace: { current: WorkspaceState | undefined } }

function ValidationOutlet({ access }: Readonly<{ access: ValidationAccess }>) {
  const workspace = useRef<WorkspaceState | undefined>(undefined)
  return <Outlet context={{ ...access, workspace } satisfies ValidationContext} />
}

function AccessNotice({ title, children }: Readonly<{ title: string; children: ReactNode }>) {
  return (
    <section className="panel identity-panel">
      <div className="panel-heading"><h1 className="access-title">{title}</h1></div>
      {children}
    </section>
  )
}
