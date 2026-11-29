import { useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  ArrowDownToLine,
  ArrowRight,
  BookOpen,
  Check,
  ChevronRight,
  FileCode2,
  FlaskConical,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trophy,
  Users,
  X,
} from "lucide-react";
import { api } from "./api";
import type { Competition, Result, Schedule } from "./api";
import { EquityChart, ReturnChart } from "./Charts";
import { ResultView } from "./ResultView";
import { TradeReplay } from "./TradeReplay";
import { DemoGuide } from "./DemoGuide";
import {
  BatchSelect,
  ConfigSummary,
  download,
  formatTime,
  Leaderboard,
  PanelHeading,
  Progress,
  Stat,
  SubmissionForm,
  TeamForm,
} from "./Workbench";
import "./styles.css";

type Role = "organizer" | "player";
const linkedAccess = new URLSearchParams(window.location.hash.slice(1)).get(
  "player",
);
if (linkedAccess) {
  sessionStorage.setItem("agentquant-player-access", linkedAccess);
  sessionStorage.setItem("agentquant-role", "player");
  sessionStorage.removeItem("agentquant-team");
  window.history.replaceState(
    null,
    "",
    window.location.pathname + window.location.search,
  );
}
type Page = "evaluation" | "leaderboard" | "guide";
const pages = [
  { id: "evaluation" as Page, name: "评测", icon: FlaskConical },
  { id: "leaderboard" as Page, name: "排行榜", icon: Trophy },
  { id: "guide" as Page, name: "演示说明", icon: BookOpen },
];
const stageNames = {
  SCHEDULED: "调试尚未开始",
  DEBUG: "调试期",
  FINAL: "最终评测期",
  CLOSED: "评测窗口已结束",
};
const runStatuses = {
  QUEUED: "排队中",
  RUNNING: "运行中",
  SUCCEEDED: "已完成",
  FAILED: "失败",
};

function App() {
  const [role, setRole] = useState<Role>(() => {
    const saved = sessionStorage.getItem("agentquant-role");
    if (saved === "organizer" || saved === "player") return saved;
    return sessionStorage.getItem("agentquant-player-access")
      ? "player"
      : "organizer";
  });
  const [teamId, setTeamId] = useState(
    () => sessionStorage.getItem("agentquant-team") ?? "",
  );
  const [data, setData] = useState<Competition>();
  const [page, setPage] = useState<Page>("evaluation");
  const [batchId, setBatchId] = useState("");
  const [replayTeamId, setReplayTeamId] = useState("");
  const [debugRunId, setDebugRunId] = useState("");
  const [debugResult, setDebugResult] = useState<Result>();
  const [showDebugHistory, setShowDebugHistory] = useState(false);
  const [detail, setDetail] = useState<{
    runId: string;
    name: string;
    result: Result;
  }>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  useEffect(() => {
    if (!message) return;
    const timer = window.setTimeout(() => setMessage(""), 5000);
    return () => clearTimeout(timer);
  }, [message]);
  const [playerUrl, setPlayerUrl] = useState("");
  const identity = useRef({ role, teamId });
  identity.current = { role, teamId };
  api.setViewer(role, teamId);
  const finalKey = useRef<string | undefined>(undefined);
  const reload = useCallback(async () => {
    const snapshot = await api.competition();
    if (identity.current.role === role && identity.current.teamId === teamId)
      setData(snapshot);
    return snapshot;
  }, [role, teamId]);
  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        await reload();
      } catch (reason) {
        if (!cancelled) setError((reason as Error).message);
      }
      if (!cancelled) timer = setTimeout(() => void poll(), 1800);
    }
    void poll();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [reload]);
  useEffect(() => {
    if (!teamId && data?.teams[0]) setTeamId(data.teams[0].id);
  }, [data?.teams, teamId]);
  const currentTeam = data?.teams.find((team) => team.id === teamId);
  const ownSubmissions =
    data?.submissions.filter((item) => item.team_id === teamId) ?? [];
  const ownIds = new Set(ownSubmissions.map((item) => item.id));
  const debugRuns =
    data?.validation_runs.filter((run) => ownIds.has(run.submission_id)) ?? [];
  const debugRun =
    debugRuns.find((run) => run.id === debugRunId) ?? debugRuns[0];
  const batch =
    data?.batches.find((item) => item.id === batchId) ?? data?.batches[0];
  const currentBatch = data?.batches.find(
    (item) => item.round_number === data.round_number,
  );
  const entries = batch?.entries ?? [];
  const organizer = role === "organizer";
  const replayEntries = (
    page === "evaluation" ? (currentBatch?.entries ?? []) : entries
  ).filter(
    (entry) =>
      entry.run.status === "SUCCEEDED" &&
      (organizer || entry.team_id === teamId),
  );
  const replayEntry =
    replayEntries.find(
      (entry) =>
        entry.team_id ===
        (page === "evaluation" ? teamId : replayTeamId || teamId),
    ) ?? replayEntries[0];
  const canDebug = data?.allowed_actions.debug ?? false;
  const canViewBoard = data?.allowed_actions.leaderboard ?? false;
  useEffect(() => {
    if (!canViewBoard) {
      setPage((current) =>
        current === "leaderboard" ? "evaluation" : current,
      );
      setDetail(undefined);
    }
  }, [canViewBoard]);
  useEffect(() => {
    let cancelled = false;
    setDebugResult(undefined);
    if (debugRun?.status === "SUCCEEDED") {
      void api
        .result(debugRun.id)
        .then((result) => {
          if (!cancelled) setDebugResult(result);
        })
        .catch((reason: Error) => {
          if (!cancelled) setError(reason.message);
        });
    }
    return () => {
      cancelled = true;
    };
  }, [debugRun?.id, debugRun?.status, role, teamId]);
  useEffect(() => {
    if (!detail) return;
    const close = (event: KeyboardEvent) => {
      if (event.key === "Escape") setDetail(undefined);
    };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [detail]);

  async function act(operation: () => Promise<unknown>, success = "") {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await operation();
      await reload();
      setMessage(success);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function changeTeam(value: string) {
    if (!organizer) return;
    setPlayerUrl("");
    sessionStorage.setItem("agentquant-team", value);
    setData(undefined);
    setDetail(undefined);
    setTeamId(value);
    setDebugRunId("");
    setError("");
  }
  async function switchRole(nextRole: Role) {
    if (nextRole === role || busy) return;
    setBusy(true);
    setError("");
    try {
      if (nextRole === "player") {
        const selected = teamId || data?.teams[0]?.id;
        if (!selected) throw new Error("请先在赛方视图创建或载入队伍");
        const access = await api.playerAccess(selected);
        sessionStorage.setItem("agentquant-player-access", access.token);
        sessionStorage.setItem("agentquant-team", access.team.id);
        setTeamId(access.team.id);
      }
      sessionStorage.setItem("agentquant-role", nextRole);
      setData(undefined);
      setDetail(undefined);
      setDebugResult(undefined);
      setDebugRunId("");
      setMessage("");
      setRole(nextRole);
    } catch (reason) {
      setError((reason as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function evaluate(submissionId?: string) {
    const key = submissionId
      ? crypto.randomUUID()
      : (finalKey.current ??= crypto.randomUUID());
    await act(
      async () => {
        const response = await api.evaluate(submissionId, key);
        if (response.run) setDebugRunId(response.run.id);
        if (response.batch_id) {
          setBatchId(response.batch_id);
          finalKey.current = undefined;
        }
      },
      submissionId ? "调试已开始" : "最终评测已开始",
    );
  }
  async function exportTrace(runId: string) {
    await act(async () =>
      download(
        `trace-${runId}.jsonl`,
        await api.trace(runId),
        "application/x-ndjson",
      ),
    );
  }
  async function showResult(runId: string, name: string) {
    await act(async () =>
      setDetail({ runId, name, result: await api.result(runId) }),
    );
  }
  function exportBoard() {
    if (!batch) return;
    const rows = [
      ["排名", "队伍", "策略", "净收益率", "最大回撤", "期末净值"],
      ...entries.map((item) => [
        item.rank ?? "",
        item.team_name,
        item.strategy_name,
        item.metrics?.net_return ?? "",
        item.metrics?.max_drawdown ?? "",
        item.metrics?.final_equity ?? "",
      ]),
    ];
    download(
      `leaderboard-${batch.id}.csv`,
      "\uFEFF" +
        rows
          .map((row) =>
            row
              .map((value) => `"${String(value).replaceAll('"', '""')}"`)
              .join(","),
          )
          .join("\n"),
      "text/csv;charset=utf-8",
    );
  }

  return (
    <div className="app-shell">
      <div className="app-content">
        <header className="topbar">
          <a className="brand" href="#" onClick={() => setPage("evaluation")}>
            <span className="brand-mark" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            <span>AgentQuant</span>
          </a>
          <nav aria-label="主导航">
            {pages.map((item) => (
              <button
                key={item.id}
                className={`nav-item ${page === item.id ? "active" : ""}`}
                disabled={item.id === "leaderboard" && !canViewBoard}
                title={
                  item.id === "leaderboard" && !canViewBoard
                    ? "最终期开放"
                    : undefined
                }
                onClick={() => setPage(item.id)}
              >
                <item.icon size={19} />
                {item.name}
                {item.id === "leaderboard" && !canViewBoard && (
                  <small className="nav-hint">最终期开放</small>
                )}
                {page === item.id && <ChevronRight size={15} />}
              </button>
            ))}
          </nav>
          <div className="topbar-actions">
            <div className="role-switch" role="group" aria-label="角色切换">
              <button
                type="button"
                aria-pressed={organizer}
                disabled={busy}
                onClick={() => void switchRole("organizer")}
              >
                <ShieldCheck size={16} />
                赛方
              </button>
              <button
                type="button"
                aria-pressed={!organizer}
                disabled={busy || (organizer && !data?.teams.length)}
                onClick={() => void switchRole("player")}
              >
                <Users size={16} />
                选手
              </button>
            </div>
            {organizer && data && (
              <label className="identity-select">
                评测模式
                <select
                  aria-label="评测模式"
                  value={
                    data.mode_control === "manual"
                      ? data.stage === "DEBUG"
                        ? "debug"
                        : "final"
                      : ""
                  }
                  disabled={busy || data.phase === "RUNNING"}
                  onChange={(event) =>
                    void act(
                      () => api.mode(event.target.value as "debug" | "final"),
                      event.target.value === "debug"
                        ? "已切换为调试模式"
                        : "已进入最终期，策略已封存",
                    )
                  }
                >
                  <option value="" disabled>
                    自动 · {stageNames[data.stage]}
                  </option>
                  <option value="debug">调试</option>
                  <option value="final">最终评测</option>
                </select>
              </label>
            )}
          </div>
        </header>
        <main>
          <div className="page-heading">
            <div className="page-title">
              <h1>
                {page === "evaluation"
                  ? "策略评测"
                  : page === "leaderboard"
                    ? "排行榜"
                    : "演示说明"}
              </h1>
              {page !== "guide" && (
                <span className="phase-pill">
                  {data ? stageNames[data.stage] : "连接中"}
                </span>
              )}
            </div>
            {page !== "guide" && (
              <div className="heading-actions">
                <span className="data-label">合成行情</span>
                <button
                  className="icon-button"
                  aria-label="刷新数据"
                  onClick={() => void act(reload)}
                  disabled={busy}
                >
                  <RefreshCw size={16} />
                </button>
              </div>
            )}
          </div>
          {error && (
            <div className="notice error" role="alert">
              {error}
              <button onClick={() => setError("")} aria-label="关闭错误">
                <X size={15} />
              </button>
            </div>
          )}
          {message && (
            <div className="notice success" role="status">
              <Check size={17} />
              {message}
              <button onClick={() => setMessage("")} aria-label="关闭提示">
                <X size={15} />
              </button>
            </div>
          )}
          {page === "guide" && <DemoGuide />}
          {data && (
            <>
              {page === "evaluation" &&
                data.allowed_actions.manage_schedule && (
                  <SchedulePanel
                    data={data}
                    busy={busy}
                    save={(schedule) =>
                      act(() => api.schedule(schedule), "赛程已保存")
                    }
                  />
                )}
              {!data.teams.length && page === "evaluation" && (
                <section className="welcome panel">
                  <div>
                    <h2>准备多队比赛演示</h2>
                    <p>
                      {organizer
                        ? "载入五支队伍，演示两个时间段内的完整评测流程。"
                        : "等待赛方创建队伍并开放调试。"}
                    </p>
                  </div>
                  {organizer && (
                    <button
                      className="primary"
                      disabled={busy || !canDebug}
                      onClick={() =>
                        void act(() => api.seed(), "演示队伍已载入")
                      }
                    >
                      <Plus size={16} />
                      载入演示队伍
                    </button>
                  )}
                </section>
              )}
              {page === "evaluation" && (
                <>
                  <section className="panel team-strip">
                    <div>
                      {organizer ? (
                        <label className="team-choice">
                          队伍
                          <select
                            aria-label="当前队伍"
                            value={teamId}
                            onChange={(event) => changeTeam(event.target.value)}
                          >
                            {data.teams.map((team) => (
                              <option key={team.id} value={team.id}>
                                {team.name}
                              </option>
                            ))}
                          </select>
                        </label>
                      ) : (
                        <strong className="bound-team" aria-label="当前队伍">
                          {currentTeam?.name ?? "读取本队信息…"}
                        </strong>
                      )}
                    </div>
                    {organizer && (
                      <details className="team-management">
                        <summary>队伍管理</summary>
                        <div className="organizer-team-actions">
                          <TeamForm
                            busy={busy || !canDebug}
                            create={(name) =>
                              act(async () => {
                                const team = await api.team(name);
                                setTeamId(team.id);
                              }, "队伍已创建")
                            }
                          />
                          <button
                            disabled={busy || !teamId}
                            onClick={() =>
                              void act(async () => {
                                const access = await api.playerAccess(teamId);
                                setPlayerUrl(
                                  `${window.location.origin}${window.location.pathname}#player=${access.token}`,
                                );
                              }, "已生成绑定当前队伍的选手入口")
                            }
                          >
                            <Users size={15} />
                            生成选手入口
                          </button>
                          {playerUrl && (
                            <a
                              className="player-entry-link"
                              href={playerUrl}
                              target="_blank"
                              rel="noopener noreferrer"
                            >
                              打开本队选手端 ↗
                            </a>
                          )}
                        </div>
                      </details>
                    )}
                  </section>
                  {canDebug ? (
                    <>
                      <div className="submission-grid">
                        <section className="panel">
                          <PanelHeading title="提交策略" />
                          <SubmissionForm
                            teamId={teamId || undefined}
                            busy={busy}
                            frozen={!data.allowed_actions.submit}
                            submit={(body) =>
                              act(() => api.submit(body), "策略已保存")
                            }
                          />
                        </section>
                        <section className="panel">
                          <PanelHeading title="策略版本" />
                          <div className="strategy-list">
                            {ownSubmissions.map((item) => {
                              const latestRun = debugRuns.find(
                                (run) => run.submission_id === item.id,
                              );
                              const selected =
                                currentTeam?.selected_submission_id === item.id;
                              return (
                                <article
                                  className={`strategy-card ${selected ? "selected" : ""}`}
                                  key={item.id}
                                >
                                  <div className="strategy-card-top">
                                    <div>
                                      <h3>{item.name}</h3>
                                      <p>{formatTime(item.created_at)}</p>
                                    </div>
                                    {selected && (
                                      <span className="tag">
                                        <Check size={12} />
                                        最终选择
                                      </span>
                                    )}
                                  </div>
                                  <ConfigSummary submission={item} />
                                  <div className="strategy-actions">
                                    <button
                                      disabled={
                                        busy ||
                                        latestRun?.status === "QUEUED" ||
                                        latestRun?.status === "RUNNING"
                                      }
                                      onClick={() => void evaluate(item.id)}
                                    >
                                      <ArrowRight size={14} />
                                      训练数据调试
                                    </button>
                                    <button
                                      disabled={busy || selected}
                                      onClick={() =>
                                        void act(
                                          () => api.select(teamId, item.id),
                                          "最终策略已选定",
                                        )
                                      }
                                    >
                                      <Check size={14} />
                                      {selected ? "已选定" : "选为最终策略"}
                                    </button>
                                    {latestRun && (
                                      <button
                                        disabled={
                                          !["SUCCEEDED", "FAILED"].includes(
                                            latestRun.status,
                                          )
                                        }
                                        onClick={() =>
                                          setDebugRunId(latestRun.id)
                                        }
                                      >
                                        {runStatuses[latestRun.status]}
                                      </button>
                                    )}
                                  </div>
                                </article>
                              );
                            })}
                            {!ownSubmissions.length && (
                              <p className="empty">提交第一份策略后即可调试</p>
                            )}
                          </div>
                        </section>
                      </div>
                    </>
                  ) : (
                    <section className="panel final-entry">
                      <div>
                        <h2>
                          {currentBatch?.published_at
                            ? "最终成绩已发布"
                            : currentBatch?.status === "COMPLETED"
                              ? "评测完成，待发布"
                              : organizer
                                ? "最终评测"
                                : "等待最终成绩"}
                        </h2>
                      </div>
                      <div className="heading-actions">
                        {organizer && data.allowed_actions.final_test && (
                          <button
                            className="primary"
                            disabled={busy}
                            onClick={() => void evaluate()}
                          >
                            <FlaskConical size={17} />
                            启动最终统一评测
                          </button>
                        )}
                        {organizer && data.allowed_actions.publish && (
                          <button
                            className="primary"
                            disabled={busy}
                            onClick={() =>
                              void act(
                                () => api.publish(currentBatch!.id),
                                "成绩已发布",
                              )
                            }
                          >
                            <Trophy size={17} />
                            发布最终成绩
                          </button>
                        )}
                        {currentBatch?.published_at && (
                          <button onClick={() => setPage("leaderboard")}>
                            查看最终排行榜
                            <ArrowRight size={15} />
                          </button>
                        )}
                      </div>
                    </section>
                  )}
                  {!canDebug && replayEntry && (
                    <TradeReplay
                      key={replayEntry.run.id}
                      runId={replayEntry.run.id}
                      title={`${replayEntry.team_name} · ${replayEntry.strategy_name}`}
                    />
                  )}
                  {currentBatch && !canDebug && (
                    <section className="panel final-tasks">
                      <PanelHeading title={currentBatch.name} />
                      <Progress batch={currentBatch} />
                      {currentBatch.excluded_teams.length > 0 && (
                        <p className="form-note">
                          以下队伍未在截止前提交有效版本，本轮缺席评测：
                          {currentBatch.excluded_teams.join("、")}
                        </p>
                      )}
                      <div className="final-task-list">
                        {currentBatch.entries
                          .filter(
                            (entry) => organizer || entry.team_id === teamId,
                          )
                          .sort((a, b) =>
                            a.team_name.localeCompare(b.team_name, "zh-CN"),
                          )
                          .map((entry) => (
                            <div className="final-task-item" key={entry.run.id}>
                              <div>
                                <strong>{entry.team_name}</strong>
                                <small>{entry.strategy_name}</small>
                              </div>
                              <span className="tag">
                                {runStatuses[entry.run.status]}
                              </span>
                              {entry.run.status === "SUCCEEDED" && (
                                <button
                                  disabled={busy}
                                  onClick={() =>
                                    void showResult(
                                      entry.run.id,
                                      entry.team_name,
                                    )
                                  }
                                >
                                  查看回放
                                </button>
                              )}
                              {entry.run.error && (
                                <span className="inline-error">
                                  {entry.run.error.message}
                                </span>
                              )}
                            </div>
                          ))}
                      </div>
                    </section>
                  )}
                  {!canDebug && debugRuns.length > 0 && (
                    <button
                      className="history-toggle"
                      onClick={() => setShowDebugHistory(!showDebugHistory)}
                    >
                      {showDebugHistory ? "收起调试记录" : "历史调试记录"}
                    </button>
                  )}
                  {debugRuns.length > 0 && (canDebug || showDebugHistory) && (
                    <section className="panel debug-results">
                      <PanelHeading
                        title="调试结果"
                        right={
                          <select
                            aria-label="调试记录"
                            className="batch-select"
                            value={debugRun?.id}
                            onChange={(event) =>
                              setDebugRunId(event.target.value)
                            }
                          >
                            {debugRuns.map((run) => (
                              <option key={run.id} value={run.id}>
                                {
                                  ownSubmissions.find(
                                    (item) => item.id === run.submission_id,
                                  )?.name
                                }{" "}
                                · {runStatuses[run.status]} ·{" "}
                                {formatTime(run.created_at)}
                              </option>
                            ))}
                          </select>
                        }
                      />
                      <div className="debug-status">
                        <span className="tag">
                          {debugRun ? runStatuses[debugRun.status] : ""}
                        </span>

                        {debugRun &&
                          ["SUCCEEDED", "FAILED"].includes(debugRun.status) && (
                            <button
                              disabled={busy}
                              onClick={() => void exportTrace(debugRun.id)}
                            >
                              <ArrowDownToLine size={15} />
                              导出 Trace
                            </button>
                          )}
                      </div>
                      {debugRun?.error && (
                        <p className="inline-error">{debugRun.error.message}</p>
                      )}
                      {debugResult && (
                        <>
                          <TradeReplay
                            runId={debugRun!.id}
                            result={debugResult}
                          />
                          <details className="ledger-details">
                            <summary>账户与成交明细</summary>
                            <ResultView result={debugResult} />
                          </details>
                        </>
                      )}
                    </section>
                  )}
                </>
              )}
              {page === "leaderboard" && canViewBoard && (
                <>
                  <section className="panel board-heading">
                    <PanelHeading
                      title={
                        batch?.published_at
                          ? "已发布成绩"
                          : organizer
                            ? "成绩预览"
                            : "等待成绩发布"
                      }
                      right={
                        <div className="heading-actions">
                          <BatchSelect
                            data={data}
                            batch={batch}
                            setBatchId={setBatchId}
                          />
                          <button
                            onClick={exportBoard}
                            disabled={!entries.length}
                          >
                            <ArrowDownToLine size={15} />
                            导出榜单
                          </button>
                        </div>
                      }
                    />
                  </section>
                  <div className="stats-grid">
                    <Stat
                      title="参赛队伍"
                      value={String(batch?.total ?? data.team_count)}
                      icon={Users}
                    />
                    <Stat
                      title="有效成绩"
                      value={String(
                        entries.filter((entry) => entry.metrics).length,
                      )}
                      icon={FileCode2}
                    />
                    <Stat
                      title="最终测试完成"
                      value={`${batch?.completed ?? 0} / ${batch?.total ?? 0}`}
                      icon={FlaskConical}
                    />
                    <Stat
                      title="领先净收益"
                      value={
                        entries[0]?.metrics
                          ? `${(Number(entries[0].metrics.net_return) * 100).toFixed(2)}%`
                          : "—"
                      }
                      icon={Trophy}
                      accent
                    />
                  </div>
                  {replayEntry && (
                    <TradeReplay
                      key={replayEntry.run.id}
                      runId={replayEntry.run.id}
                      title={replayEntry.strategy_name}
                      actions={
                        organizer ? (
                          <select
                            aria-label="回放队伍"
                            value={replayEntry.team_id}
                            onChange={(event) =>
                              setReplayTeamId(event.target.value)
                            }
                          >
                            {replayEntries.map((entry) => (
                              <option value={entry.team_id} key={entry.team_id}>
                                {entry.team_name}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <span className="replay-strategy">
                            {replayEntry.team_name}
                          </span>
                        )
                      }
                    />
                  )}
                  <div className="overview-grid">
                    <section className="panel">
                      <PanelHeading title="各队收益走势" />
                      <EquityChart entries={entries} />
                    </section>
                    <section className="panel">
                      <PanelHeading title="净收益对比" />
                      <ReturnChart entries={entries} />
                    </section>
                  </div>
                  <section className="panel">
                    <PanelHeading title="最终排名" />
                    <Leaderboard
                      entries={entries}
                      busy={busy}
                      showResult={showResult}
                      currentTeamId={organizer ? undefined : teamId}
                    />
                  </section>
                </>
              )}
            </>
          )}
        </main>
      </div>
      {detail && (
        <div className="modal-backdrop" onClick={() => setDetail(undefined)}>
          <section
            className="result-modal panel"
            role="dialog"
            aria-modal="true"
            aria-label={detail.name}
            onClick={(event) => event.stopPropagation()}
          >
            <div className="modal-heading">
              <h2>{detail.name}</h2>
              <div className="heading-actions">
                <button onClick={() => void exportTrace(detail.runId)}>
                  <ArrowDownToLine size={15} />
                  导出 Trace
                </button>
                <button
                  aria-label="关闭结果"
                  className="icon-button"
                  onClick={() => setDetail(undefined)}
                >
                  <X />
                </button>
              </div>
            </div>
            <TradeReplay runId={detail.runId} result={detail.result} />
            <details className="ledger-details">
              <summary>账户与成交明细</summary>
              <ResultView result={detail.result} />
            </details>
          </section>
        </div>
      )}
    </div>
  );
}

function SchedulePanel({
  data,
  busy,
  save,
}: {
  data: Competition;
  busy: boolean;
  save: (schedule: Schedule) => Promise<void>;
}) {
  const [values, setValues] = useState(data.schedule);
  useEffect(() => {
    setValues(data.schedule);
  }, [
    data.schedule.debug_start,
    data.schedule.debug_end,
    data.schedule.final_end,
  ]);
  return (
    <details className="schedule-panel">
      <summary>赛程设置</summary>
      <p>保存后将按赛程自动切换阶段。</p>
      <div className="schedule-periods">
        <div className={data.stage === "DEBUG" ? "period active" : "period"}>
          <span className="live-dot" />
          <strong>调试期</strong>
          <span>
            {fullTime(data.schedule.debug_start)} —{" "}
            {fullTime(data.schedule.debug_end)}
          </span>
        </div>
        <div className={data.stage === "FINAL" ? "period active" : "period"}>
          <span className="live-dot" />
          <strong>最终评测期</strong>
          <span>
            {fullTime(data.schedule.debug_end)} —{" "}
            {fullTime(data.schedule.final_end)}
          </span>
        </div>
      </div>
      <form
        className="schedule-form"
        onSubmit={(event) => {
          event.preventDefault();
          void save(values);
        }}
      >
        <label>
          调试开始
          <input
            aria-label="调试开始"
            required
            type="datetime-local"
            value={inputTime(values.debug_start)}
            onChange={(event) =>
              setValues({
                ...values,
                debug_start: fromInput(event.target.value),
              })
            }
          />
        </label>
        <label>
          调试截止 / 最终评测开始
          <input
            aria-label="调试截止"
            required
            type="datetime-local"
            value={inputTime(values.debug_end)}
            onChange={(event) =>
              setValues({
                ...values,
                debug_end: fromInput(event.target.value),
              })
            }
          />
        </label>
        <label>
          最终评测截止
          <input
            aria-label="最终评测截止"
            required
            type="datetime-local"
            value={inputTime(values.final_end)}
            onChange={(event) =>
              setValues({
                ...values,
                final_end: fromInput(event.target.value),
              })
            }
          />
        </label>
        <button className="primary" disabled={busy}>
          保存时间段
        </button>
      </form>
    </details>
  );
}
function inputTime(value: string) {
  return value
    ? new Date(new Date(value).getTime() + 8 * 3600000)
        .toISOString()
        .slice(0, 16)
    : "";
}
function fromInput(value: string) {
  return value ? new Date(`${value}+08:00`).toISOString() : "";
}
function fullTime(value: string) {
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(new Date(value));
}

createRoot(document.getElementById("root")!).render(<App />);
