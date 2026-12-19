import type { Identity } from './api'
import { Preferences } from './preferences'
import { useLanguage } from './i18n'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { CalendarClock, Activity, ChartNoAxesCombined, ChevronRight, ClipboardCheck, Database, FileText, Flag, Layers3, ListChecks, LogIn, Menu, NotebookPen, Settings2, Trophy, UsersRound, X } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { Suspense, useEffect, useLayoutEffect, useRef } from 'react'
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom'
import { homeFor, recheckSession, sessionChangeKey, sessionQuery } from './session'
import { AccountControl } from './features/account-control'
import { submissionsQuery } from './queries'
import { Loading } from './ui'

type Item = [path: string, title: string, icon: LucideIcon]
const publicPages: Item[] = [['/competition', '赛事总览', CalendarClock], ['/data', '数据与工具', Database], ['/leaderboard', '正式榜单', Trophy]]
const workspace: Item = ['/', '策略验证', ChartNoAxesCombined]
const team: Item = ['/team', '我的队伍', UsersRound]
const history: Item = ['/runs', '验证历史', Activity]
const competitor: Item[] = [workspace, history, team, ['/final-submission', '最终提交', Flag], ['/reports', '我的报告', FileText]]
const staff: Item[] = [['/admin/competition', '赛事配置', Settings2], ['/admin/official-runs', '正式批次', Layers3], ['/admin/reports', '报告与分配', ListChecks], ['/admin/leaderboards', '榜单发布', ClipboardCheck], ['/admin/operations', '运行监控', Activity]]
const review: Item = ['/reviews', '我的评审', NotebookPen]

function Brand({ to }: Readonly<{ to: string }>) {
  return <Link to={to} className="brand"><img alt="" width="30" height="30" src="/agentquant.svg" />AgentQuant</Link>
}

function NavItem({ item, onSelect }: Readonly<{ item: Item; onSelect?: () => void }>) {
  const { t } = useLanguage()
  const [to, label, Icon] = item
  return <NavLink onClick={onSelect} to={to} end={to === '/'}><Icon size={17} aria-hidden="true" />{t(label)}</NavLink>
}

function navigationFor(user: Identity | undefined, demo: boolean): { pages: Item[]; group: string } {
  if (user?.role === 'organizer') return { pages: staff, group: '赛务管理' }
  if (user?.role === 'reviewer') return { pages: [review], group: '评审工作台' }
  if (user) return { pages: user.team_id ? competitor : [team], group: '选手工作台' }
  return { pages: demo ? [workspace, history] : [], group: '匿名演示' }
}

export function Layout() {
  const { t } = useLanguage()
  const { pathname } = useLocation()
  const client = useQueryClient()
  const session = useQuery(sessionQuery)
  const user = session.data?.kind === 'authenticated' ? session.data.identity : undefined
  const accountRoute = pathname === '/login' || pathname === '/register'
  const demo = useQuery({ ...submissionsQuery('demo', 0, 1), enabled: session.data?.kind === 'anonymous' && !accountRoute })
  const { pages, group: groupName } = navigationFor(user, demo.isSuccess && session.data?.kind === 'anonymous')
  const home = user ? homeFor(user) : '/competition'
  const active = [...publicPages, ...competitor, ...staff, review].find(([to]) => pathname === to || (to !== '/' && pathname.startsWith(to + '/')))
  const titles: Record<string, string> = { '/login': '账号登录', '/register': '邀请码注册', '/submissions/upload': '上传策略 ZIP' }
  const name = t(titles[pathname] ?? (pathname.startsWith('/runs/') ? '验证结果' : active?.[1] ?? '页面不存在'))
  const group = t(groupName)
  const category = publicPages.includes(active!) ? t("赛事") : group
  const shortcuts = [...pages, ...publicPages].slice(0, 3)
  const drawer = useRef<HTMLDialogElement>(null)
  const main = useRef<HTMLElement>(null)
  const previous = useRef(pathname)
  useLayoutEffect(() => {
    document.title = name + ' · AgentQuant'
    if (previous.current === pathname) return
    previous.current = pathname
    drawer.current?.close()
    window.scrollTo(0, 0)
    main.current?.focus({ preventScroll: true })
  }, [pathname, name])
  useEffect(() => {
    const change = (event: StorageEvent) => { if (event.key === sessionChangeKey) recheckSession(client) }
    window.addEventListener('storage', change)
    return () => window.removeEventListener('storage', change)
  }, [client])
  const navigation = (onSelect?: () => void) => <>
    {!!pages.length && <div className="nav-set"><small>{group}</small>{pages.map(item => <NavItem item={item} onSelect={onSelect} key={item[0]} />)}</div>}
    <div className="nav-set"><small>{t("赛事")}</small>{publicPages.map(item => <NavItem item={item} onSelect={onSelect} key={item[0]} />)}</div>
  </>
  return <div className="shell">
    <a className="skip-link" href="#main-content">{t("跳至主要内容")}</a>
    <aside className="rail"><Brand to={home} /><nav aria-label={t("主导航")}>{navigation()}</nav></aside>
    <div className="min-w-0">
      <header className="topbar">
        <div className="crumb">{accountRoute ? t('账号') : category}<ChevronRight size={13} /><strong>{name}</strong></div>
        <div className="mobile-brand"><Brand to={home} /></div>
        <div className="topbar-tools"><Preferences />{user ? <AccountControl key={user.id + pathname} user={user} />
          : session.isSuccess && !accountRoute && <Link className="login-link" to="/login" state={{ returnTo: pathname }}>
            <LogIn size={16} aria-hidden="true" />{t("登录")}
          </Link>}</div>
      </header>
      <main tabIndex={-1} ref={main} id="main-content"><Suspense fallback={<Loading>{t("正在打开页面…")}</Loading>}><Outlet /></Suspense></main>
    </div>
    <nav className="dock" aria-label={t("快捷导航")}>
      {shortcuts.map(item => <NavItem key={item[0]} item={item} />)}
      <button onClick={() => drawer.current?.showModal()}><Menu size={17} />{t("更多")}</button>
    </nav>
    <dialog className="nav-drawer" ref={drawer} aria-label={t("全部导航")}>
      <div className="flex items-center justify-between"><Brand to={home} /><button aria-label={t("关闭导航")} className="button" onClick={() => drawer.current?.close()}><X size={18} /></button></div>
      <nav>{navigation(() => drawer.current?.close())}</nav>
    </dialog>
  </div>
}
