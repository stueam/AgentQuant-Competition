import { useLanguage } from '../i18n'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, Check, FileCode, FolderOpen, Play, Plus, SlidersHorizontal, Upload } from 'lucide-react'
import { useLayoutEffect, useRef, useState, type Ref } from 'react'
import { Link, useLocation, useNavigate, useNavigationType, useOutletContext } from 'react-router-dom'
import { api, ApiError } from '../api'
import type { Submission } from '../api'
import { formatTime } from '../format'
import { CatalogSelect } from '../catalog-select'
import { SmokeTest } from './smoke'
import { UploadDialog } from './upload'
import { rememberRun } from './run-history'
import { validationDatasetsQuery, catalogQuery, isPending, runQuery, submissionsQuery } from '../queries'
import { readLocal, validationStorageKey, writeLocal } from '../storage'
import { Feedback, Loading } from '../ui'
import { CompetitionStatus, useCompetition } from './competition-status'
import type { ValidationContext } from './validation-gate'

const pageSize = 6

export type WorkspaceState = {
  scope: string
  selected?: Submission
  dataset: string
  testWindow?: 'quick' | 'full'
  page: number
  scroll: number
  control?: string
}

type ValidationRequest = { item: Submission; context: WorkspaceState }

function useWorkspaceHistory(scope: string, previousWorkspace: ValidationContext['workspace']) {
  const location = useLocation()
  const navigationType = useNavigationType()
  const incoming = location.state as { workspace?: WorkspaceState; selected?: Submission; scope?: string } | null
  const previous = navigationType === 'POP' ? previousWorkspace.current : undefined
  const restored = incoming?.workspace?.scope === scope ? incoming.workspace : previous
  const initialSelection = restored?.selected ?? (incoming?.scope === scope ? incoming.selected : undefined)
  return { restored, initialSelection }
}

function validationAction(
  start: { error: Error | null; variables?: ValidationRequest; isPending: boolean },
  scope: string, selected: Submission | undefined, dataset: string, testWindow: 'quick' | 'full', open: boolean,
) {
  const { error, variables } = start
  const uncertain = error && variables?.item.id === selected?.id && variables?.context.dataset === dataset
    && variables.context.testWindow === testWindow && (!(error instanceof ApiError) || error.status >= 500 || error.status === 408)
  const recoverable = selected && dataset && readLocal(validationStorageKey(scope, `request.${selected.id}.${dataset}.${testWindow}`))
  const mayRun = selected && dataset && (open || uncertain || recoverable) && !start.isPending
  const quota = error instanceof ApiError && error.code === 'VALIDATION_LIMIT'
  const startLabel = testWindow === 'quick' ? '开始快速测试' : '开始完整测试'
  const actionLabel = uncertain || recoverable ? '核实或重试' : startLabel
  return { uncertain, mayRun, quota, actionLabel }
}

function UploadAction({ scope, csrf, open, buttonRef, onOpen }: Readonly<{
  scope: string; csrf?: string; open: boolean; buttonRef: Ref<HTMLButtonElement>; onOpen: () => void
}>) {
  const { t } = useLanguage()
  const pending = !!csrf && !!readLocal(validationStorageKey(scope, 'zip-registration'))
  if (!open && !pending) return null
  if (!csrf) return <Link className="button upload-action" to="/login" state={{ returnTo: '/submissions/upload' }}>
    <Upload size={16} aria-hidden="true" />{t("登录上传 ZIP")}
  </Link>
  return <button ref={buttonRef} className="button upload-action" aria-haspopup="dialog" onClick={onOpen}>
    <Upload size={16} aria-hidden="true" />{pending ? t('继续上传') : t("上传策略 ZIP")}
  </button>
}

async function startValidation(
  scope: string, csrf: string | undefined, keys: Map<string, string>, item: Submission, context: WorkspaceState,
) {
  const storageKey = validationStorageKey(scope, `request.${item.id}.${context.dataset}.${context.testWindow ?? 'quick'}`)
  const key = keys.get(storageKey) ?? readLocal(storageKey)
    ?? Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('')
  keys.set(storageKey, key)
  writeLocal(storageKey, key)
  const clear = () => { keys.delete(storageKey); writeLocal(storageKey, null) }
  try {
    const run = await api.start({ submission_id: item.id, dataset_id: context.dataset, test_window: context.testWindow ?? 'quick' }, key, csrf)
    clear()
    return run
  } catch (error) {
    if (error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 408) clear()
    throw error
  }
}

export function Workspace() {
  const { t } = useLanguage()
  const { scope, csrf, workspace: previousWorkspace } = useOutletContext<ValidationContext>()
  const { restored, initialSelection } = useWorkspaceHistory(scope, previousWorkspace)
  const navigate = useNavigate()
  const client = useQueryClient()
  const catalog = useQuery(catalogQuery)
  const competition = useCompetition(scope !== 'demo')
  const [selected, setSelected] = useState(initialSelection)
  const [datasetChoice, setDatasetChoice] = useState(restored?.dataset ?? '')
  const [testWindow, setTestWindow] = useState<'quick' | 'full'>(restored?.testWindow ?? 'quick')
  const [page, setPage] = useState(restored?.page ?? 0)
  const [editing, setEditing] = useState(false)
  const [uploading, setUploading] = useState(false)
  const uploadButton = useRef<HTMLButtonElement>(null)
  const baselineButton = useRef<HTMLButtonElement>(null)
  const [name, setName] = useState('')
  const [baselineChoice, setBaselineChoice] = useState('')
  const teamDatasets = useQuery(validationDatasetsQuery(scope))
  const datasets = scope === 'demo' ? catalog.data?.datasets : teamDatasets.data
  const dataset = datasets?.find(item => item.id === datasetChoice)?.id ?? datasets?.find(item => item.id === 'synthetic-year-v1')?.id ?? datasets?.[0]?.id ?? ''
  const baseline = catalog.data?.baselines.find(item => item.id === baselineChoice)?.id
    ?? catalog.data?.baselines.find(item => item.id === 'factor-rank')?.id ?? catalog.data?.baselines[0]?.id ?? ''
  const submissions = useQuery(submissionsQuery(scope, page * pageSize, pageSize + 1))
  const hasNextPage = (submissions.data?.length ?? 0) > pageSize
  const [recentId, setRecentId] = useState(() => readLocal(validationStorageKey(scope, 'last-run')))
  const recent = useQuery({ ...runQuery(scope, recentId ?? ''), enabled: !!recentId,
    refetchInterval: ({ state }) => !state.error && isPending(state.data) ? 2000 : false,
  })
  const restore = useRef(restored)
  const live = useRef(false)
  const starting = useRef(false)
  const keys = useRef(new Map<string, string>())

  useLayoutEffect(() => {
    live.current = true
    return () => { live.current = false }
  }, [])

  useLayoutEffect(() => {
    if (submissions.isPending || !restore.current) return
    const { scroll, control } = restore.current
    const frame = requestAnimationFrame(() => {
      const target = document.getElementById(control ?? '') ?? document.getElementById('start-validation')
      target?.focus({ preventScroll: true })
      window.scrollTo(0, scroll)
      restore.current = undefined
    })
    return () => cancelAnimationFrame(frame)
  }, [submissions.isPending])

  const workspace = (control: string): WorkspaceState => ({ scope, selected, dataset, testWindow, page, scroll: window.scrollY, control })
  function refreshStage(error: Error) {
    if (error instanceof ApiError && error.code === 'VALIDATION_CLOSED') competition.query.refetch()
  }
  const save = useMutation({
    mutationFn: () => api.submit({ name: name.trim(), source: { kind: 'baseline', baseline_id: baseline } }, csrf),
    onSuccess: (submission) => {
      client.invalidateQueries({ queryKey: ['participant', scope, 'submissions'] })
      if (!live.current) return
      setSelected(submission)
      setName('')
      setEditing(false)
      baselineButton.current?.focus()
      start.reset()
      setPage(0)
    },
    onError: refreshStage,
  })
  const start = useMutation({
    mutationFn: ({ item, context }: ValidationRequest) =>
      startValidation(scope, csrf, keys.current, item, context),
    onSuccess: (run, { item, context }) => {
      rememberRun(scope, run.id, run.created_at)
      writeLocal(validationStorageKey(scope, `recent.${item.id}`), run.id)
      writeLocal(validationStorageKey(scope, 'last-run'), run.id)
      if (live.current) setRecentId(run.id)
      if (!live.current) return
      client.setQueryData(runQuery(scope, run.id).queryKey, run)
      const position = { ...context, scroll: window.scrollY }
      previousWorkspace.current = position
      navigate(`/runs/${run.id}`, { state: { workspace: position, submission: item } })
    },
    onError: refreshStage,
    onSettled: () => { starting.current = false },
  })
  const archive = selected?.source.kind === 'archive'
  const { uncertain, mayRun, quota, actionLabel } = validationAction(start, scope, selected, dataset, testWindow, competition.open)
  const hasVersions = !!selected || !!submissions.data?.length || page > 0

  return (
    <>
      <header className="page-heading workspace-heading">
        <h1>{t("策略验证")}</h1>
        {scope === 'demo' && <CompetitionStatus competition={competition} demo />}
      </header>
      {competition.query.error && scope !== 'demo' && <Feedback error={competition.query.error} retry={() => { competition.query.refetch() }} />}
      {competition.state && !competition.open && scope !== 'demo' && <p className="muted">{t("验证提交已截止")}</p>}
      <div className={hasVersions ? 'verification-grid' : 'workspace-start'}>
        {hasVersions && <section className="panel current-validation">
          <div className="panel-heading"><SlidersHorizontal size={18} aria-hidden="true" /><h2>{t("本次验证")}</h2></div>
          <div className="current-version" aria-live="polite">
            <FileCode size={19} aria-hidden="true" />
            <div><small>{t("当前策略版本")}</small>
              <strong>{selected?.name ?? t("尚未选择策略")}</strong>
              {selected && <code>{versionLabel(selected)}</code>}
            </div>
          </div>
          {archive && csrf && <details><summary>{t("人工样例试运行（可选）")}</summary>
            <p className="muted">{t("可直接在授权验证集上测试。人工样例试运行和验证共享每日额度。")}</p>
            <SmokeTest key={selected.id} id={selected.id} scope={scope} csrf={csrf} open={competition.open} />
          </details>}
          {(scope === 'demo' ? catalog : teamDatasets).isPending && <Loading>{t("正在读取数据目录…")}</Loading>}
          {scope === 'demo' && catalog.isError && <Feedback error={catalog.error} retry={() => { catalog.refetch() }} />}
          {teamDatasets.error && <Feedback error={teamDatasets.error} retry={() => { teamDatasets.refetch() }} />}
          <label className="dataset-label" htmlFor="dataset">{t("验证数据")}</label>
          <CatalogSelect id="dataset" label={t("验证数据")} entries={datasets} value={dataset}
            placeholder={t("暂无可用数据集")} disabled={start.isPending} showId
            onChange={value => { setDatasetChoice(value); start.reset() }} />
          <fieldset className="test-window-options" disabled={start.isPending}>
            <legend>{t('测试周期')}</legend>
            <label htmlFor="window-quick" aria-label={t('2 个月快速测试')} data-selected={testWindow === 'quick'}><input id="window-quick" type="radio" name="test-window" value="quick" checked={testWindow === 'quick'} onChange={() => { setTestWindow('quick'); start.reset() }} />
              <span><strong>{t('2 个月快速测试')}</strong><small>{t('快速验证策略，动态回放交易过程')}</small></span></label>
            <label htmlFor="window-full" aria-label={t('一年完整测试')} data-selected={testWindow === 'full'}><input id="window-full" type="radio" name="test-window" value="full" checked={testWindow === 'full'} onChange={() => { setTestWindow('full'); start.reset() }} />
              <span><strong>{t('一年完整测试')}</strong><small>{t('覆盖完整年度，查看净值与详细结果')}</small></span></label>
          </fieldset>
          <p className="muted test-window-note">{t('取所选数据末尾的对应区间；实际覆盖以结果日期为准。人工演示行情不代表真实市场。')}</p>
          {quota ? <p className="feedback" role="alert">{t("本队今日验证额度已用完（北京时间）。")}</p>
            : start.error && <Feedback error={start.error} />}
          {uncertain && <p className="muted">{t("结果待核实。重试将复用原请求。")}</p>}
          <button id="start-validation" type="button" className="button primary" aria-disabled={!mayRun}
            onClick={() => {
              if (!selected || !mayRun || starting.current) return
              starting.current = true
              start.mutate({ item: selected, context: workspace('start-validation') })
            }}>
            <Play size={16} aria-hidden="true" />{start.isPending ? t("正在发起…") : t(actionLabel)}
          </button>
          {scope !== 'demo' && competition.state && <small>{t("每队每日验证上限")} · {competition.state.settings?.daily_validation_limit ?? 20}</small>}
        </section>}

        <section className="panel history-panel">
          <div className="history-head">
            <h2 id="history-title">{t("提交历史")}</h2>
            <div className="submission-actions">
              <UploadAction scope={scope} csrf={csrf} open={competition.open} buttonRef={uploadButton} onOpen={() => setUploading(true)} />
              {(competition.open || editing) && <button type="button" ref={baselineButton} className="button secondary" aria-expanded={editing}
                aria-controls="baseline-form" disabled={!competition.open || save.isPending}
                onClick={() => { setEditing(!editing); save.reset() }}>
                <Plus size={16} aria-hidden="true" />{t("使用内置策略")}
              </button>}
            </div>
          </div>
          {editing && <form id="baseline-form" className="submission-form baseline-form" onSubmit={event => {
            event.preventDefault()
            if (competition.open && name.trim() && baseline && !save.isPending) save.mutate()
          }}>
            <label htmlFor="baseline">{t("内置策略")}</label>
            <CatalogSelect id="baseline" label={t("内置策略")} entries={catalog.data?.baselines} value={baseline}
              placeholder={t("暂无可选策略")} disabled={save.isPending} onChange={setBaselineChoice} />
            {scope !== 'demo' && catalog.error && <Feedback error={catalog.error} retry={() => { catalog.refetch() }} />}
            <label htmlFor="submission-name">{t("提交名称")}</label>
            <input id="submission-name" required maxLength={80} value={name}
              onChange={event => setName(event.target.value)} disabled={save.isPending} />
            {save.isError && <><Feedback error={save.error} /><button type="button" className="button secondary" onClick={() => { submissions.refetch() }}>{t("核对提交历史")}</button></>}
            <button className="button secondary" disabled={!competition.open || !baseline || !name.trim() || save.isPending}>
              {save.isPending ? t("正在保存…") : t("保存提交")}
            </button>
          </form>}
          {save.isSuccess && <output className="success-message">{t("已保存 ·")} {versionLabel(save.data)}</output>}
          {submissions.isPending && <Loading>{t("正在读取提交记录…")}</Loading>}
          {submissions.isError && <Feedback error={submissions.error} retry={() => { submissions.refetch() }} />}
          {submissions.data?.length === 0 && <div className="empty history-empty">
            <FolderOpen size={24} aria-hidden="true" />
            <strong>{page ? t("没有更多提交") : t("暂无提交")}</strong>
            {!page && competition.open && <span>{csrf ? t('上传策略包或保存内置策略后，即可选择版本进行验证。') : t('保存内置策略即可开始演示验证。')}</span>}
          </div>}
          {!!submissions.data?.length && (
            <ul className="submission-list" aria-labelledby="history-title">
              {submissions.data.slice(0, pageSize).map(item => {
                const source = item.source
                const baselineName = source.kind === 'baseline' && catalog.data?.baselines.find(b => b.id === source.baseline_id)?.name
                const translatedName = baselineName && t(baselineName)
                const task = readLocal(validationStorageKey(scope, `recent.${item.id}`))
                const control = `recent-${item.id}`
                const sourceLabel = source.kind === 'archive' ? t("自定义 ZIP") : t("内置 · {0}", translatedName || source.baseline_id)
                const active = selected?.id === item.id
                return <li key={item.id} className="submission-row" data-selected={active}>
                  <label className="submission-choice">
                    <input className="sr-only" type="radio" name="submission" checked={active} disabled={start.isPending}
                      aria-label={t("选择 {0} {1}", item.name, versionLabel(item))}
                      onChange={() => { start.reset(); setSelected(item) }} />
                    <span className="choice-mark" aria-hidden="true">{active && <Check size={13} strokeWidth={3} />}</span>
                    <span className="submission-info">
                      <span className="submission-title"><strong>{item.name}</strong><code title={versionLabel(item)}>{item.version == null ? item.id.slice(0, 8) : versionLabel(item)}</code></span>
                      <span className="submission-meta">
                        <span>{sourceLabel}</span>
                        <time dateTime={item.created_at}>{formatTime(item.created_at)}</time>
                      </span>
                    </span>
                  </label>
                  {task && <Link id={control} className="recent-link text-link" to={`/runs/${task}`}
                    state={{ workspace: workspace(control), submission: item }}
                    onClick={() => { previousWorkspace.current = workspace(control) }}>
                    {t("最近任务")} <ArrowUpRight size={14} aria-hidden="true" />
                  </Link>}
                </li>
              })}
            </ul>
          )}
          {(page > 0 || hasNextPage) && (
            <nav className="pagination" aria-label={t("提交分页")}>
              <button className="button secondary" disabled={!page} onClick={() => setPage(page - 1)}>{t("上一页")}</button>
              <span>{t("第")} {page + 1} {t("页")}</span>
              <button className="button secondary" disabled={!hasNextPage}
                onClick={() => setPage(page + 1)}>{t("下一页")}</button>
            </nav>
          )}
        </section>
        {recentId && <section className="panel recent-panel"><div className="panel-heading"><h2>{t("本机最近验证")}</h2></div>
          {recent.isPending && <Loading>{t("正在读取验证任务…")}</Loading>}
          {recent.error && <Feedback error={recent.error} retry={() => { recent.refetch() }} />}
          {recent.data && <div className="recent-summary">
            <strong>{t(datasets?.find(d => d.id === recent.data.dataset_id)?.name ?? recent.data.dataset_id)}</strong>
            <span className={`badge status-${recent.data.status.toLowerCase()}`}>{t(({ QUEUED: '排队中', RUNNING: '运行中', SUCCEEDED: '已完成', FAILED: '评测失败' })[recent.data.status])}</span>
            <time dateTime={recent.data.created_at}>{formatTime(recent.data.created_at)}</time>
            <Link id="last-run" className="text-link" to={`/runs/${recentId}`} state={{ workspace: workspace('last-run') }}
              onClick={() => { previousWorkspace.current = workspace('last-run') }}>{t("查看任务")} <ArrowUpRight size={14} /></Link></div>}
        </section>}
      </div>
      {uploading && <UploadDialog onClose={saved => {
        setUploading(false)
        if (saved) { setSelected(saved); setPage(0); start.reset() }
        requestAnimationFrame(() => uploadButton.current?.focus())
      }} />}
    </>
  )
}

export function versionLabel(item: Submission) {
  return item.version == null ? item.id : `v${item.version}`
}
