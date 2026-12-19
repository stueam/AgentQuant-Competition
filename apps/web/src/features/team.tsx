import { textField } from '../form-data'
import { useLanguage } from '../i18n'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Copy, UserPlus, UsersRound } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { Link, Navigate, useLocation } from 'react-router-dom'
import { api } from '../api'
import type { Identity, Team } from '../api'
import { teamQuery } from '../queries'
import { announceSessionChange, homeFor, sessionQuery, setSession } from '../session'
import { Feedback, Loading } from '../ui'
import { validationReturnTo } from './account'

export function TeamPage() {
  const { t } = useLanguage()
  const session = useQuery(sessionQuery)
  const location = useLocation()
  const target = validationReturnTo(location.state)
  const returnTo = target && !/^\/(admin|reviews)(\/|$)/.test(target) ? target : undefined
  if (session.data?.kind === 'authenticated' && session.data.identity.role !== 'participant') {
    return <Navigate to={homeFor(session.data.identity)} replace />
  }

  return (
    <>
      <header className="page-heading"><h1>{t("我的队伍")}</h1></header>
      {session.isPending && <Loading>{t("正在读取会话…")}</Loading>}
      {session.isError && <Feedback error={session.error} retry={() => { session.refetch() }} />}
      {session.isSuccess && (session.data.kind === 'authenticated' ? (
        <AccountTeam identity={session.data.identity} returnTo={returnTo} key={session.data.identity.id} />
      ) : (
        <section className="panel identity-panel">
          <div className="panel-heading">
            <span className="section-icon"><UsersRound size={20} /></span>
            <h2>{session.data.kind === 'expired' ? t("会话已失效，请重新登录") : t("登录后可创建或加入队伍")}</h2>
          </div>
          <Link className="button primary" to="/login" state={{ returnTo }}>{t("前往登录")} <ArrowRight size={16} aria-hidden="true" /></Link>
        </section>
      ))}
    </>
  )
}

function AccountTeam({ identity, returnTo }: Readonly<{ identity: Identity; returnTo?: string }>) {
  const inviteKey = (teamId: string) => 'agentquant.invite.' + identity.id + '.' + teamId
  const [inviteCode, setInviteCode] = useState(() => {
    try { return identity.team_id && identity.captain ? sessionStorage.getItem(inviteKey(identity.team_id)) ?? '' : '' }
    catch { return '' }
  })
  const client = useQueryClient()

  function showTeam(team: Team, code = '') {
    const current = client.getQueryData(sessionQuery.queryKey)
    if (current?.kind !== 'authenticated' || current.identity.csrf_token !== identity.csrf_token) return
    const member = team.members.find((item) => item.id === identity.id)
    try {
      if (code && member?.captain) sessionStorage.setItem(inviteKey(team.id), code)
      else sessionStorage.removeItem(inviteKey(team.id))
    } catch { /* The code is still available in the creation response. */ }
    setSession(client, { kind: 'authenticated', identity: { ...identity, team_id: team.id, captain: member?.captain ?? false } })
    client.setQueryData(teamQuery(identity.id, team.id).queryKey, team)
    setInviteCode(code)
    announceSessionChange()
  }

  return (
    <div className="team-layout">
      {identity.team_id ? (
        <TeamDetails identity={identity} onTransfer={showTeam} teamId={identity.team_id} inviteCode={inviteCode} returnTo={returnTo} />
      ) : <TeamForms csrf={identity.csrf_token} onTeam={showTeam} />}
    </div>
  )
}

function TeamDetails({ identity, onTransfer, teamId, inviteCode, returnTo }: Readonly<{
  identity: Identity; onTransfer: (team: Team) => void; teamId: string; inviteCode: string; returnTo?: string
}>) {
  const { t } = useLanguage()
  const team = useQuery(teamQuery(identity.id, teamId))
  const [copied, setCopied] = useState('')
  const transfer = useMutation({
    mutationFn: (member: string) => api.transferCaptain(teamId, member, identity.csrf_token),
    onSuccess: result => onTransfer(result),
    onError: () => team.refetch(),
  })
  return (
    <div className="team-overview"><section className="team-roster">
      <div className="panel-heading">
        <span className="section-icon blue"><UsersRound size={20} /></span>
        <h2>{team.data?.name ?? t("队伍详情")}</h2>
      </div>
      {team.isPending && <Loading>{t("正在读取队伍成员…")}</Loading>}
      {team.isError && <Feedback error={team.error} retry={() => { team.refetch() }} />}
      {team.isSuccess && (
        <><h3>{t("队伍成员")} · {team.data.members.length}</h3><ul className="member-list">
          {team.data.members.map((member) => (
            <li key={member.id}><strong>{member.username}</strong><span className={member.captain ? 'badge' : 'muted'}>{member.captain ? t("队长") : t("成员")}</span>
              {!member.captain && identity.captain && <button className="button" disabled={transfer.isPending} onClick={() => {
                if (window.confirm(t("将最终提交权限移交给 ") + member.username + '？')) transfer.mutate(member.id)
              }}>{t("移交队长")}</button>}</li>
          ))}
        </ul></>
      )}
      {transfer.error && <Feedback error={transfer.error} />}
      <div className="identity-actions">
        <Link className="button primary" to={returnTo ?? '/'}>{returnTo && returnTo !== '/' ? t("继续参赛") : t("进入策略验证")} <ArrowRight size={16} aria-hidden="true" /></Link>
      </div>
    </section><section className="team-invitations"><div className="panel-heading"><UserPlus size={18} /><h2>{t("邀请队员")}</h2></div>
      {identity.captain && inviteCode ? <>
        <code className="invite-token">{inviteCode}</code>
        <button className="button" onClick={async () => {
          try { await navigator.clipboard.writeText(inviteCode); setCopied('已复制组队码') }
          catch { setCopied('请选择并复制上方组队码') }
        }}><Copy size={15} />{t("复制组队码")}</button>
        {copied && <output>{t(copied)}</output>}
      </> : <p>{identity.captain ? t("请使用建队时保存的组队码邀请队友。服务端仅在建队时返回原码。") : t("请向队长获取组队码。")}</p>}
      <p className="muted">{t("队友登录参赛账号后，在「我的队伍」中输入组队码即可加入。")}</p>
    </section></div>
  )
}

function TeamForms({ csrf, onTeam }: Readonly<{ csrf: string; onTeam: (team: Team, code?: string) => void }>) {
  const { t } = useLanguage()
  const create = useMutation({
    mutationFn: (name: string) => api.createTeam({ name }, csrf),
    onSuccess: ({ invite_code, ...team }) => onTeam(team, invite_code),
    gcTime: 0,
  })
  const join = useMutation({
    mutationFn: (invite_code: string) => api.joinTeam({ invite_code }, csrf),
    onSuccess: (team) => onTeam(team),
    gcTime: 0,
  })
  const busy = create.isPending || join.isPending

  function submit(event: FormEvent<HTMLFormElement>, field: string, mutate: (value: string) => void) {
    event.preventDefault()
    const value = textField(new FormData(event.currentTarget), field).trim()
    if (value && !busy) mutate(value)
  }

  return (
    <div className="workspace-grid catalog-grid">
      <section className="panel">
        <div className="panel-heading"><span className="section-icon"><UsersRound size={20} /></span><h2>{t("创建队伍")}</h2></div>
        <form className="submission-form" onSubmit={(event) => submit(event, 'team_name', create.mutate)}>
          <label htmlFor="team-name">{t("队名")}</label>
          <input id="team-name" name="team_name" required maxLength={80} disabled={busy} />
          {create.isError && <Feedback error={create.error} />}
          <button type="submit" className="button primary" disabled={busy}>{create.isPending ? t("正在创建…") : t("创建队伍")}</button>
        </form>
      </section>
      <section className="panel">
        <div className="panel-heading"><span className="section-icon blue"><UsersRound size={20} /></span><h2>{t("加入队伍")}</h2></div>
        <form className="submission-form" onSubmit={(event) => submit(event, 'team_invite', join.mutate)}>
          <label htmlFor="team-invite-code">{t("组队码")}</label>
          <input id="team-invite-code" name="team_invite" required minLength={32} maxLength={128} disabled={busy}
            autoComplete="off" spellCheck={false} />
          {join.isError && <Feedback error={join.error} />}
          <button type="submit" className="button primary" disabled={busy}>{join.isPending ? t("正在加入…") : t("加入队伍")}</button>
        </form>
      </section>
    </div>
  )
}
