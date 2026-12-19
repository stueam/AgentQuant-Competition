import { useLanguage } from '../i18n'
import { useQuery } from '@tanstack/react-query'
import { BookOpen, Database, Download, Layers3 } from 'lucide-react'
import { sessionQuery } from '../session'
import { DownloadLink } from './download-link'
import { datasetQuery, catalogQuery } from '../queries'
import { Feedback, Loading } from '../ui'

const entrantDocs = 'https://github.com/stueam/AgentQuant-Competition/blob/main/entrants/'
const replayStrategy = new URL('../../../../entrants/agentquant-strategy-v1.zip?no-inline', import.meta.url).href
const manualFinancingStrategy = new URL('../../../../entrants/agentquant-manual-financing-v1.zip?no-inline', import.meta.url).href
const replayTrace = new URL('../../../../entrants/sample-trace.jsonl?no-inline', import.meta.url).href

export function CatalogPage() {
  const { t } = useLanguage()
  const catalog = useQuery(catalogQuery)
  const session = useQuery(sessionQuery)
  const user = session.data?.kind === 'authenticated' ? session.data.identity : undefined
  const scope = user?.role === 'participant' && user.team_id ? user.id + ':' + user.team_id : 'demo'
  const teamData = useQuery(datasetQuery(scope))
  return (
    <>
      <header className="page-heading"><h1>{t("数据与工具")}</h1></header>
      {catalog.isPending && <Loading>{t("正在读取目录…")}</Loading>}
      {catalog.isError && <Feedback error={catalog.error} retry={() => { catalog.refetch() }} />}
      {catalog.data && (
        <div className="workspace-grid catalog-grid">
          <section className="panel">
            <div className="panel-heading"><span className="section-icon blue"><Database size={20} /></span><h2>{scope === 'demo' ? t("公开数据集") : t("队伍可见数据集")}</h2></div>
            {scope === 'demo' ? <CatalogList items={catalog.data.datasets} empty={t("暂无公开数据集。")} /> : <>
              {teamData.isPending && <Loading>{t("正在读取数据版本…")}</Loading>}
              {teamData.error && <Feedback error={teamData.error} retry={() => { teamData.refetch() }} />}
              {teamData.data?.length === 0 && <p className="empty">{t("暂无可用数据集。")}</p>}
              {teamData.data?.map(item => <div key={item.id} className="dataset-row"><div><strong>{t(item.name)}</strong><br /><code>{item.id}</code></div>
                <DownloadLink id={item.id} kind="dataset" csrf={user!.csrf_token} /></div>)}
            </>}
          </section>
          <section className="panel">
            <div className="panel-heading"><span className="section-icon"><Layers3 size={20} /></span><h2>{t("内置策略")}</h2></div>
            <CatalogList items={catalog.data.baselines} empty={t("暂无可用内置策略。")} />
          </section>
        </div>
      )}
      <section className="resource-band">
        <h2>{t("开发工具与样例")}</h2>
        {[
          ['Python SDK', '/resources/agentquant-sdk-v1.zip', 'agentquant-sdk-v1.zip', '策略协议 v1 · Python / Pydantic 2'],
          ['因子数据样例', '/resources/factor-sample.json', 'factor-sample.json', '公开演示数据 · JSON'],
          ['策略 ZIP 样例', replayStrategy, 'agentquant-strategy-v1.zip', '可上传的因子排序策略'],
          ['自主融资策略样例', manualFinancingStrategy, 'agentquant-manual-financing-v1.zip', '可修改借还款时点、金额与目标仓位'],
          ['样例 Trace', replayTrace, 'sample-trace.jsonl', '与因子排序策略对应的评测记录'],
        ].map(([title, url, file, description]) => <a className="resource-download" href={url} download={file} key={file}>
          <span><strong>{t(title)}</strong><small>{t(description)}</small></span><Download size={18} aria-hidden="true" />
        </a>)}
      </section>
      <section className="resource-band">
        <h2>{t("选手资料")}</h2>
        {[
          ['比赛规则（赛前稿）', 'rules.md'],
          ['SDK 快速开始', 'sdk.md'],
          ['回放与 Trace 说明', 'replay.md'],
        ].map(([title, file]) => <a className="resource-download" href={entrantDocs + file} key={file}>
          <strong>{t(title)}</strong><BookOpen size={18} aria-hidden="true" />
        </a>)}
      </section>
      <section className="resource-band"><h2>{t("数据字段")}</h2><dl className="field-dictionary">
        {[
          ['id / schema_version', '数据版本标识与文件格式版本'],
          ['columns', '匿名因子字段及单位'],
          ['trading_dates', '按顺序排列的交易日'],
          ['rows[].asset_id', '匿名证券标识'],
          ['rows[].trading_date', '该条记录所属交易日'],
          ['rows[].available_at', '因子实际可用时间，决策时仅使用已可用的数据'],
          ['rows[].values', '按因子名索引的数值，缺失值为 null'],
        ].map(([field, description]) => <div key={field}><dt><code>{field}</code></dt><dd>{t(description)}</dd></div>)}
      </dl></section>
    </>
  )
}

function CatalogList({ items, empty }: Readonly<{ items: { id: string; name: string }[]; empty: string }>) {
  const { t } = useLanguage()
  if (!items.length) return <p className="empty">{empty}</p>
  return (
    <ul className="catalog-list">
      {items.map((item) => <li key={item.id}><strong>{t(item.name)}</strong><code>{item.id}</code></li>)}
    </ul>
  )
}
