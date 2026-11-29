import { useState } from "react";
import type { FormEvent, ReactNode } from "react";
import {
  Users,
  Trophy,
  ChevronRight,
  Check,
  Plus,
  ArrowDownToLine,
  LockKeyhole,
} from "lucide-react";
import { api } from "./api";
import type {
  Batch,
  BatchEntry,
  Competition,
  StrategyParameters,
  Submission,
} from "./api";
import { colors } from "./Charts";

const money = new Intl.NumberFormat("zh-CN", {
  style: "currency",
  currency: "CNY",
  maximumFractionDigits: 2,
});
const percent = (value: unknown) =>
  `${Number(value) > 0 ? "+" : ""}${(Number(value) * 100).toFixed(2)}%`;
const statuses: Record<string, string> = {
  QUEUED: "排队中",
  RUNNING: "评测中",
  SUCCEEDED: "评测完成",
  FAILED: "评测失败",
};
const strategyNames: Record<string, string> = {
  "factor-rank": "因子排序",
  "buy-hold": "买入持有",
  cash: "现金持有",
};
const defaults: StrategyParameters = {
  factor: "f001",
  top_k: 3,
  exposure_bps: 8000,
  rebalance_days: 3,
  ascending: false,
};

export function Stat({
  title,
  value,
  accent,
}: {
  title: string;
  value: string;
  icon?: typeof Users;
  accent?: boolean;
}) {
  return (
    <section className={`stat-card ${accent ? "accent" : ""}`}>
      <div className="stat-label">{title}</div>
      <strong>{value}</strong>
    </section>
  );
}
export function PanelHeading({
  title,
  right,
}: {
  title: string;
  right?: ReactNode;
}) {
  return (
    <div className="panel-heading">
      <div>
        <h2>{title}</h2>
      </div>
      {right}
    </div>
  );
}
export function BatchSelect({
  data,
  batch,
  setBatchId,
}: {
  data: Competition;
  batch?: Batch;
  setBatchId: (id: string) => void;
}) {
  if (!data.batches.length) return null;
  return (
    <select
      aria-label="测试批次"
      className="batch-select"
      value={batch?.id}
      onChange={(event) => setBatchId(event.target.value)}
    >
      {data.batches.map((item) => (
        <option key={item.id} value={item.id}>
          {item.name}
        </option>
      ))}
    </select>
  );
}
export function Progress({ batch }: { batch?: Batch }) {
  const value = batch
    ? ((batch.completed + batch.failed) / batch.total) * 100
    : 0;
  return (
    <div className="progress-wrap">
      <div
        className="progress"
        role="progressbar"
        aria-label="测试完成进度"
        aria-valuenow={value}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <span style={{ width: `${value}%` }} />
      </div>
      <small>
        {batch
          ? `${Math.round(value)}% 已完成${batch.failed ? ` · ${batch.failed} 队失败` : ""}`
          : "等待开始"}
      </small>
    </div>
  );
}
export function Leaderboard({
  entries,
  busy,
  showResult,
  compact = false,
  currentTeamId,
}: {
  entries: BatchEntry[];
  busy: boolean;
  showResult: (id: string, name: string) => void;
  compact?: boolean;
  currentTeamId?: string;
}) {
  return (
    <div className="table-scroll">
      <table className="leaderboard-table">
        <thead>
          <tr>
            <th>排名</th>
            <th>队伍 / 策略</th>
            <th>净收益率</th>
            <th>最大回撤</th>
            {!compact && (
              <>
                <th>期末净值</th>
                <th>费用</th>
                <th>成交笔数</th>
              </>
            )}
            <th>结果</th>
          </tr>
        </thead>
        <tbody>
          {entries.map((entry, index) => (
            <tr key={entry.team_id}>
              <td>
                <span className={`rank ${entry.rank === 1 ? "first" : ""}`}>
                  {entry.rank === 1 ? (
                    <Trophy size={15} />
                  ) : (
                    (entry.rank ?? "—")
                  )}
                </span>
              </td>
              <td>
                <div className="table-team">
                  <span
                    className="color-dot"
                    style={{ background: colors[index % colors.length] }}
                  />
                  <strong>
                    {entry.team_name}
                    <small>{entry.strategy_name}</small>
                  </strong>
                </div>
              </td>
              <td
                className={
                  Number(entry.metrics?.net_return) >= 0
                    ? "positive"
                    : "negative"
                }
              >
                {entry.metrics ? percent(entry.metrics.net_return) : "—"}
              </td>
              <td>
                {entry.metrics
                  ? `${(Number(entry.metrics.max_drawdown) * 100).toFixed(2)}%`
                  : "—"}
              </td>
              {!compact && (
                <>
                  <td>
                    {entry.metrics
                      ? money.format(Number(entry.metrics.final_equity))
                      : "—"}
                  </td>
                  <td>
                    {entry.metrics
                      ? money.format(Number(entry.metrics.total_fees))
                      : "—"}
                  </td>
                  <td>{entry.trade_count}</td>
                </>
              )}
              <td>
                <button
                  className="text-button"
                  disabled={
                    busy ||
                    !entry.metrics ||
                    (currentTeamId !== undefined &&
                      currentTeamId !== entry.team_id)
                  }
                  onClick={() =>
                    showResult(entry.run.id, `${entry.team_name} · 测试结果`)
                  }
                >
                  {entry.metrics ? "回放" : statuses[entry.run.status]}
                  <ChevronRight size={13} />
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {!entries.length && (
        <p className="empty">统一测试完成后，队伍成绩将在这里展示。</p>
      )}
    </div>
  );
}
export function ConfigSummary({ submission }: { submission: Submission }) {
  const p = submission.source.parameters ?? defaults;
  return (
    <div className="config-summary">
      <span>{p.factor}</span>
      <span>{p.top_k} 只持股</span>
      <span>仓位 {Number(p.exposure_bps) / 100}%</span>
      <span>{p.rebalance_days} 日调仓</span>
    </div>
  );
}
export function TeamForm({
  busy,
  create,
}: {
  busy: boolean;
  create: (name: string) => Promise<void>;
}) {
  const [name, setName] = useState("");
  return (
    <form
      className="team-form"
      onSubmit={(event) => {
        event.preventDefault();
        void create(name).then(() => setName(""));
      }}
    >
      <input
        aria-label="新队伍名称"
        placeholder="新队伍名称"
        value={name}
        maxLength={80}
        onChange={(event) => setName(event.target.value)}
        required
      />
      <button disabled={busy || !name.trim()}>
        <Plus size={16} />
        创建队伍
      </button>
    </form>
  );
}
export function SubmissionForm({
  teamId,
  busy,
  frozen,
  submit,
}: {
  teamId?: string;
  busy: boolean;
  frozen: boolean;
  submit: (body: Parameters<typeof api.submit>[0]) => Promise<void>;
}) {
  const [name, setName] = useState("");
  const [baseline, setBaseline] = useState("factor-rank");
  const [parameters, setParameters] = useState<StrategyParameters>(defaults);
  const [importError, setImportError] = useState("");
  async function importFile(file?: File) {
    if (!file) return;
    try {
      if (file.size > 128 * 1024) throw new Error("策略配置文件需小于 128 KB");
      const body = JSON.parse(await file.text());
      if (
        typeof body.name !== "string" ||
        body.source?.kind !== "baseline" ||
        !strategyNames[body.source.baseline_id]
      )
        throw new Error("请导入模板导出的策略配置 JSON");
      const config = { ...defaults, ...body.source.parameters };
      if (
        !["f001", "f002", "f003"].includes(config.factor) ||
        typeof config.ascending !== "boolean" ||
        !Number.isInteger(config.top_k) ||
        config.top_k < 1 ||
        config.top_k > 8 ||
        !Number.isInteger(config.exposure_bps) ||
        config.exposure_bps < 100 ||
        config.exposure_bps > 10000 ||
        !Number.isInteger(config.rebalance_days) ||
        config.rebalance_days < 1 ||
        config.rebalance_days > 20 ||
        !body.name.trim() ||
        body.name.length > 80
      )
        throw new Error("请检查因子、持股数、仓位、调仓间隔和策略名称");
      setName(body.name);
      setBaseline(body.source.baseline_id);
      setParameters(config);
      setImportError("");
    } catch (reason) {
      setImportError((reason as Error).message);
    }
  }
  const body = {
    name,
    team_id: teamId,
    source: { kind: "baseline" as const, baseline_id: baseline, parameters },
  };
  return (
    <form
      className="submission-form"
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        void submit(body);
      }}
    >
      {frozen && (
        <div className="form-note">
          <LockKeyhole size={15} />
          本轮已封存，开启新一轮后可提交
        </div>
      )}
      <label>
        策略名称
        <input
          required
          maxLength={80}
          placeholder="例如：三因子轮动 v2"
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
      </label>
      <label>
        策略模板
        <select
          aria-label="策略模板"
          value={baseline}
          onChange={(event) => setBaseline(event.target.value)}
        >
          {Object.entries(strategyNames).map(([id, title]) => (
            <option key={id} value={id}>
              {title}
            </option>
          ))}
        </select>
      </label>
      <div className="form-grid">
        <label>
          匿名因子
          <select
            value={parameters.factor}
            onChange={(event) =>
              setParameters({
                ...parameters,
                factor: event.target.value as StrategyParameters["factor"],
              })
            }
          >
            {["f001", "f002", "f003"].map((factor) => (
              <option key={factor}>{factor}</option>
            ))}
          </select>
        </label>
        <label>
          持股数量
          <input
            type="number"
            min={1}
            max={8}
            required
            value={parameters.top_k}
            onChange={(event) =>
              setParameters({
                ...parameters,
                top_k: Number(event.target.value),
              })
            }
          />
        </label>
        <label>
          目标仓位 / 基点
          <input
            type="number"
            min={100}
            max={10000}
            step={100}
            required
            value={parameters.exposure_bps}
            onChange={(event) =>
              setParameters({
                ...parameters,
                exposure_bps: Number(event.target.value),
              })
            }
          />
        </label>
        <label>
          调仓间隔 / 交易日
          <input
            type="number"
            min={1}
            max={20}
            required
            value={parameters.rebalance_days}
            onChange={(event) =>
              setParameters({
                ...parameters,
                rebalance_days: Number(event.target.value),
              })
            }
          />
        </label>
      </div>
      <label className="checkbox-label">
        <input
          type="checkbox"
          checked={parameters.ascending}
          onChange={(event) =>
            setParameters({ ...parameters, ascending: event.target.checked })
          }
        />
        优先选择因子值较低的标的
      </label>
      <div className="form-actions">
        <button
          className="primary"
          disabled={busy || frozen || !teamId || !name.trim()}
        >
          <Plus size={16} />
          提交新版本
        </button>
        <button
          type="button"
          onClick={() =>
            download(
              "strategy-template.json",
              JSON.stringify(
                { ...body, name: name || "我的策略", team_id: undefined },
                null,
                2,
              ),
              "application/json",
            )
          }
        >
          <ArrowDownToLine size={15} />
          配置模板
        </button>
        <label className="file-import">
          导入 JSON
          <input
            aria-label="导入策略 JSON"
            type="file"
            accept=".json,application/json"
            onChange={(event) => void importFile(event.target.files?.[0])}
          />
        </label>
      </div>
      {importError && (
        <p className="inline-error" role="alert">
          {importError}
        </p>
      )}
    </form>
  );
}
export function download(name: string, text: string, type: string) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
export function formatTime(value: string) {
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(new Date(value));
}
