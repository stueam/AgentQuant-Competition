import { textField } from '../form-data'
import { useLanguage, translate } from '../i18n'
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { formatTime } from '../format'
import { api } from '../api'
import type { CompetitionSettings, Schema } from '../api'
import { Feedback } from '../ui'

export function RegistrationInvites({ csrf }: Readonly<{ csrf: string }>) {
  const { t } = useLanguage()
  const [role, setRole] = useState<Schema['RegistrationInvite']['role']>('participant')
  const invite = useMutation({ mutationFn: () => api.invite(role, csrf), gcTime: 0 })
  return <details className="panel invite-settings"><summary>{t("注册邀请码")}</summary>
    <div className="submission-form">
      <label>{t("账号角色")}<select value={role} onChange={e => { setRole(e.target.value as typeof role); invite.reset() }} disabled={invite.isPending}>
        <option value="participant">{t("选手")}</option><option value="reviewer">{t("评委")}</option><option value="organizer">{t("组织者")}</option></select></label>
      <button className="button secondary" disabled={invite.isPending} onClick={() => invite.mutate()}>{t("签发邀请码")}</button>
      {invite.error && <Feedback error={invite.error} />}{invite.data && <output><code>{invite.data.invite_code}</code><br />{t("有效至")} {formatTime(invite.data.expires_at)}</output>}
    </div>
  </details>
}

export function CompleteOfficialCalendar({ csrf, refresh }: Readonly<{ csrf: string; refresh: () => Promise<unknown> }>) {
  const { t } = useLanguage()
  const [dates, setDates] = useState('')
  const [cutoff, setCutoff] = useState('')
  const [ready, setReady] = useState('')
  const save = useMutation({
    mutationFn: () => api.completeOfficialCalendar({
      official_trading_dates: dates.trim().split(/[\s,，]+/),
      official_last_decision_at: cutoff + ':00+08:00',
      official_ready_at: ready ? ready + ':00+08:00' : undefined,
    }, csrf),
    onSuccess: refresh,
  })
  return <form className="submission-form" onSubmit={event => {
    event.preventDefault()
    if (!save.isPending && window.confirm(t('确认补齐旧赛事日历？原数据集、交易及评分规则保持锁定。'))) save.mutate()
  }}>
    <h2>{t('补齐旧赛事日历')}</h2>
    <p className="muted">{t('首次正式批次前，补齐旧配置缺失的交易日历和末日决策时刻。日期须与赛方批准的完整日历一致。')}</p>
    <label>{t('完整交易日历')}<textarea required rows={4} value={dates} onChange={event => setDates(event.target.value)} disabled={save.isPending} /></label>
    <p className="muted">{t('每行一个 YYYY-MM-DD，也可用逗号分隔。')}</p>
    <label>{t('末日决策截止（北京时间）')}<input type="datetime-local" required value={cutoff} onChange={event => setCutoff(event.target.value)} disabled={save.isPending} /></label>
    <label>{t('补录数据就绪时间（北京时间，可选）')}<input type="datetime-local" value={ready} onChange={event => setReady(event.target.value)} disabled={save.isPending} /></label>
    {save.error && <Feedback error={save.error} />}
    <button className="button primary" disabled={!dates.trim() || !cutoff || save.isPending}>{t('确认补录')}</button>
  </form>
}

const rehearsalDataset = 'synthetic-official-v1'

function parseOfficialSettings(text: string): CompetitionSettings | undefined {
  try {
    const settings: Partial<CompetitionSettings> | null = JSON.parse(text)
    if (!settings || typeof settings.official_dataset_id !== 'string'
      || !/^[a-z0-9][a-z0-9_-]{0,63}$/.test(settings.official_dataset_id)
      || settings.official_dataset_id === rehearsalDataset || settings.official_dataset_id === 'synthetic-v1'
      || typeof settings.trading_rules?.version !== 'string' || !settings.trading_rules.version.trim()
      || typeof settings.scoring_rules?.version !== 'string' || !settings.scoring_rules.version.trim()
      || settings.trading_rules.version === 'demo-v1' || settings.scoring_rules.version === 'demo-score-v1'
      || typeof settings.official_first_date !== 'string' || typeof settings.official_last_date !== 'string'
      || !Array.isArray(settings.official_trading_dates) || settings.official_trading_dates.length < 2
      || (settings.official_input_trading_dates != null && (!Array.isArray(settings.official_input_trading_dates) || settings.official_input_trading_dates.length < 3))
      || !Number.isInteger(settings.daily_validation_limit) || !Number.isInteger(settings.quant_weight_bps)
      || ![settings.validation_deadline, settings.official_ready_at, settings.official_last_decision_at, settings.report_deadline]
        .every(value => typeof value === 'string' && Number.isFinite(Date.parse(value)))) return undefined
    return settings as CompetitionSettings
  } catch {
    return undefined
  }
}

function optionalJson<T>(data: FormData, key: string): T | undefined {
  const text = textField(data, key).trim()
  if (!text) return
  try { return JSON.parse(text) as T } catch { throw new Error(translate("请检查交易与评分规则的 JSON 格式。")) }
}

export function Configuration({ csrf, refresh }: Readonly<{ csrf: string; refresh: () => Promise<unknown> }>) {
  const { t } = useLanguage()
  const [mode, setMode] = useState('')
  const [configuration, setConfiguration] = useState('')
  const official = mode === 'official' ? parseOfficialSettings(configuration) : undefined
  const configure = useMutation({
    mutationFn: (form: FormData) => {
      if (mode === 'official' && official) return api.configure(official, csrf)
      if (mode !== 'rehearsal') throw new Error(t("请检查正式配置"))
      const field = (key: string) => textField(form, key).trim()
      const time = (key: string) => field(key) ? field(key) + ':00+08:00' : undefined
      let trading = optionalJson<Schema['Rules-Input']>(form, 'trading')
      if (form.get('financing') === 'on') {
        trading = {
          ...(trading ?? { version: 'daily-margin-v1', initial_cash: '100000.00', fee_bps: '2', lot_size: 100,
            slippage_bps: '0', min_commission: '0', sell_tax_bps: '0', transfer_fee_bps: '0',
            allow_odd_lot_sale: true, money_decimals: 2, rounding: 'ROUND_HALF_UP', cost_schedule: [] }),
          financing_enabled: true, execution_model: 'margin_next_open', max_weight_bps: 15000,
          max_exposure_bps: 15000, annual_interest_rate: '0.08', warning_equity_ratio: '0.60', liquidation_equity_ratio: '0.55',
        }
      }
      return api.configure({
        validation_deadline: time('deadline')!, official_ready_at: time('ready')!,
        daily_validation_limit: Number(field('limit')), max_worker_attempts: Number(field('attempts')),
        quant_weight_bps: Math.round(Number(field('weight')) * 100),
        official_dataset_id: rehearsalDataset,
        official_first_date: field('first') || undefined, official_last_date: field('last') || undefined,
        report_deadline: time('report'), report_supplement_deadline: time('supplement'),
        trading_rules: trading,
        scoring_rules: optionalJson<Schema['ScoringRules-Input']>(form, 'scoring'),
      }, csrf)
    },
    onSettled: refresh,
  })
  return <form className="submission-form config-form" onSubmit={e => {
    e.preventDefault()
    if (window.confirm(t("确认启用赛事配置？生效后将锁定。"))) configure.mutate(new FormData(e.currentTarget))
  }}>
    <h2>{t("赛程与配额")}</h2>
    <label>{t("赛事模式")}<select required value={mode} onChange={e => { setMode(e.target.value); configure.reset() }} disabled={configure.isPending}>
      <option value="">{t("请选择")}</option><option value="rehearsal">{t("人工行情演练")}</option><option value="official">{t("正式比赛")}</option>
    </select></label>
    {mode === 'official' && <>
      <label>{t("正式配置 JSON")}<textarea required rows={8} value={configuration} onChange={e => setConfiguration(e.target.value)} spellCheck={false} /></label>
      <p className="muted">{t('一年输入、末月计分：official_input_trading_dates 填写完整12个月交易日历，official_trading_dates 填写最后1个月计分交易日历。')}</p>
      {configuration.trim() && !official && <output>{t("请检查正式配置")}</output>}
      {official && <p>{t("正式数据")} · <code>{official.official_dataset_id}</code> · {official.trading_rules?.version} · {official.scoring_rules?.version}
        {official.official_input_trading_dates && <> · {t('输入交易日')} {official.official_input_trading_dates.length} · {t('计分交易日')} {official.official_trading_dates?.length}</>}</p>}
    </>}
    {mode === 'rehearsal' && <><div className="fields-grid">
      <label>{t("验证截止（北京时间）")}<input type="datetime-local" name="deadline" required /></label>
      <label>{t("正式数据就绪（北京时间）")}<input type="datetime-local" name="ready" required /></label>
      <label>{t("每队每日验证上限")}<input type="number" name="limit" min="1" max="1000" defaultValue="20" required /></label>
      <label>{t("最大执行尝试次数")}<input type="number" name="attempts" min="1" max="10" defaultValue="2" required /></label>
      <label>{t("量化权重（%）")}<input type="number" name="weight" min=".01" max="99.99" step=".01" required /></label>
    </div>
      <label className="inline-check"><input type="checkbox" name="financing" />{t('启用融资账户（最高1.5倍）')}</label>
      <p className="muted">{t('融资年利率8%，按自然日计息；自有资金占比低于60%预警、55%强平。赛事配置生效后锁定。')}</p>
      <details><summary>{t("正式数据、报告窗口与规则版本")}</summary><div className="fields-grid">
      <p>{t("正式数据 ID")} · <code>{rehearsalDataset}</code></p>
      <label>{t("首个交易日")}<input type="date" name="first" /></label><label>{t("最后交易日")}<input type="date" name="last" /></label>
      <label>{t("报告截止（北京时间）")}<input type="datetime-local" name="report" /></label>
      <label>{t("补交截止（北京时间）")}<input type="datetime-local" name="supplement" /></label>
      <label>{t("交易规则 JSON")}<textarea name="trading" rows={4} /></label><label>{t("评分规则 JSON")}<textarea name="scoring" rows={4} /></label>
    </div></details></>}
    {configure.error && <Feedback error={configure.error} />}<button className="button primary" disabled={configure.isPending || !mode || (mode === 'official' && !official)}>{t("启用赛事配置")}</button>
  </form>
}
