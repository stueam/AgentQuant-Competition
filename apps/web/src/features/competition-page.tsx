import { useLanguage } from '../i18n'
import { CompetitionStatus, useCompetition } from './competition-status'
import { formatTime } from '../format'
import { BookOpen, Megaphone } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { sessionQuery } from '../session'

export function CompetitionPage() {
  const { t } = useLanguage()
  const competition = useCompetition()
  const session = useQuery(sessionQuery)
  const settings = competition.state?.settings
  const scheduleNotice = competition.state ? t("正式赛程尚未公布。") : t("正在核对赛程…")
  const events = [
    [t("验证截止"), settings?.validation_deadline], [t("正式数据就绪"), settings?.official_ready_at],
    [t("报告截止"), settings?.report_deadline], [t("报告补交截止"), settings?.report_supplement_deadline],
  ]
  return <>
    <header className="page-heading workspace-heading"><h1>{t("赛事总览")}</h1><CompetitionStatus competition={competition} /></header>
    <section className="notice-board"><div className="panel-heading"><Megaphone size={19} /><h2>{t("赛事公告")}</h2></div>
      <article><h3>{t("赛程通知")}</h3><p>{settings ? t("策略验证将于 {0}（北京时间）截止。", formatTime(settings.validation_deadline)) :
        scheduleNotice}</p></article>
      <article><h3>{t("参赛须知")}</h3><p>{t("选手在验证集上迭代策略，封榜前由队长确认最终版本。正式测试成绩与研究报告共同计入总成绩。")}</p>
        {session.data?.kind === 'anonymous' && <Link className="text-link" to="/register">{t("使用邀请码注册")}</Link>}
      </article>
    </section>
    <div className="workspace-grid">
      <section className="panel"><h2>{t("赛程安排")}</h2><dl className="metadata">{events.map(([name, date]) =>
        <div key={name}><dt>{name}</dt><dd>{date ? formatTime(date) : t("待公布")}</dd></div>)}</dl></section>
      <section className="panel"><h2>{t("评测规则")}</h2><dl className="metadata">
        <div><dt>{t("规则版本")}</dt><dd>{competition.state?.rules_version ?? t("待公布")}</dd></div>
        <div><dt>{t("量化权重")}</dt><dd>{settings ? settings.quant_weight_bps / 100 + '%' : t("待公布")}</dd></div>
      </dl></section>
    </div>
    <section className="resource-band"><div className="panel-heading"><BookOpen size={18} /><h2>{t("回测入门")}</h2></div>
      <p>{t("训练集用于研究，验证集用于检验改进。净收益率已扣除交易成本，最大回撤衡量从历史高点到后续低点的损失幅度。")}</p>
      <Link to="/data" className="text-link">{t("查看数据与策略样例")}</Link>
    </section>
  </>
}
