import { useMutation, useQueryClient } from '@tanstack/react-query'
import { LogOut, UserRound } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { api, type Identity } from '../api'
import { useLanguage } from '../i18n'
import { announceSessionChange, setSession } from '../session'
import { Feedback } from '../ui'

const roles = { participant: '参赛选手', organizer: '组织者', reviewer: '评委' }

export function AccountControl({ user }: Readonly<{ user: Identity }>) {
  const { t } = useLanguage()
  const client = useQueryClient()
  const navigate = useNavigate()
  const logout = useMutation({
    mutationFn: () => api.logout(user.csrf_token),
    onSuccess: () => {
      setSession(client, { kind: 'anonymous' })
      announceSessionChange()
      navigate('/login', { replace: true })
    },
  })
  return <div className="pref-control">
    <button type="button" className="pref-button account-trigger" aria-label={t('账号')} popoverTarget="account-panel">
      <UserRound size={18} aria-hidden="true" />
    </button>
    <span className="pref-tip" role="tooltip">{t('账号')}</span>
    <div id="account-panel" popover="auto" className="account-panel" aria-label={t('账号')}>
      <strong>{user.username}</strong><small>{t(roles[user.role])}</small>
      {user.role === 'reviewer' && <div className="reviewer-id"><small>{t('评委 ID')}</small><code>{user.id}</code></div>}
      <button className="account-logout" type="button" disabled={logout.isPending} onClick={() => logout.mutate()}>
        <LogOut size={16} aria-hidden="true" />{logout.isPending ? t('正在退出…') : t('退出登录')}
      </button>
      {logout.error && <Feedback error={logout.error} />}
    </div>
  </div>
}
