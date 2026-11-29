"""Local multi-team competition demo, sharing the evaluator's durable job queue."""

import json
import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, model_validator

from .contracts import (
    BaselineSource, Contract, CreateRun, CreateSubmission, EquityPoint, EvaluationResult,
    Metrics, Run, StrategyParameters, Submission, Title,
)
from .demo_catalog import DATASET_RULES, TEST_DATASET_ID, TRAINING_DATASET_ID, VALIDATION_DATASET_ID
from .jobs import IdempotencyConflict, JobStore, read_run

SCHEMA = """
CREATE TABLE IF NOT EXISTS competition_teams (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS competition_selections (
    team_id TEXT PRIMARY KEY REFERENCES competition_teams(id), submission_id TEXT NOT NULL REFERENCES submissions(id)
);
CREATE TABLE IF NOT EXISTS competition_batches (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL, published_at TEXT,
    idempotency_key TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS competition_entries (
    batch_id TEXT NOT NULL REFERENCES competition_batches(id), team_id TEXT NOT NULL REFERENCES competition_teams(id),
    submission_id TEXT NOT NULL REFERENCES submissions(id), run_id TEXT NOT NULL REFERENCES runs(id),
    PRIMARY KEY (batch_id, team_id)
);
CREATE TABLE IF NOT EXISTS competition_state (id INTEGER PRIMARY KEY CHECK (id = 1), frozen INTEGER NOT NULL);
INSERT OR IGNORE INTO competition_state (id, frozen) VALUES (1, 0);
CREATE TABLE IF NOT EXISTS competition_schedule (
    id INTEGER PRIMARY KEY CHECK (id=1), debug_start TEXT NOT NULL, debug_end TEXT NOT NULL, final_end TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS competition_frozen (
    team_id TEXT PRIMARY KEY REFERENCES competition_teams(id),
    submission_id TEXT REFERENCES submissions(id), frozen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS demo_player_access (
    token_hash TEXT PRIMARY KEY, team_id TEXT NOT NULL REFERENCES competition_teams(id)
);
"""


class CompetitionError(Exception):
    def __init__(self, code: str, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.code, self.status = code, status


class TeamCreate(Contract):
    name: Title


class Team(TeamCreate):
    id: UUID
    created_at: datetime
    selected_submission_id: UUID | None = None


class Selection(Contract):
    submission_id: UUID


class Schedule(Contract):
    debug_start: AwareDatetime
    debug_end: AwareDatetime
    final_end: AwareDatetime

    @model_validator(mode="after")
    def check_order(self) -> "Schedule":
        if not self.debug_start < self.debug_end < self.final_end:
            raise ValueError("调试开始、调试截止和最终评测截止必须依次递增")
        return self


class Viewer(Contract):
    role: Literal["player", "organizer"] = "player"
    team_id: UUID | None = None


class ModeSelection(Contract):
    mode: Literal["debug", "final"]


class PlayerAccessRequest(Contract):
    team_id: UUID


class PlayerAccess(Contract):
    token: str
    team: Team


class EvaluateRequest(Contract):
    submission_id: UUID | None = None


class EvaluateResponse(Contract):
    kind: Literal["debug", "final"]
    run: Run | None = None
    batch_id: UUID | None = None


class AllowedActions(Contract):
    submit: bool
    debug: bool
    final_test: bool
    publish: bool
    manage_schedule: bool
    leaderboard: bool


class BatchEntry(Contract):
    team_id: UUID
    team_name: str
    submission: Submission | None
    strategy_name: str
    run: Run
    rank: int | None = None
    metrics: Metrics | None = None
    equity: tuple[EquityPoint, ...] = ()
    trade_count: int = 0
    rejection_count: int = 0


class Batch(Contract):
    id: UUID
    name: str
    created_at: datetime
    published_at: datetime | None
    dataset_id: str = TEST_DATASET_ID
    rules_version: str = DATASET_RULES[TEST_DATASET_ID]
    status: str
    total: int
    completed: int
    failed: int
    entries: tuple[BatchEntry, ...]
    round_number: int = 1
    excluded_teams: tuple[str, ...] = ()


class Competition(Contract):
    name: str = "AgentQuant 量化策略挑战赛"
    phase: str
    stage: Literal["SCHEDULED", "DEBUG", "FINAL", "CLOSED"]
    mode_control: Literal["schedule", "manual"]
    team_count: int
    server_time: datetime
    schedule: Schedule
    round_number: int
    viewer: Viewer
    allowed_actions: AllowedActions
    data_notice: str = "演示使用合成行情与匿名因子，排行榜由评测器实际运行生成。"
    validation_dataset_id: str = VALIDATION_DATASET_ID
    training_dataset_id: str = TRAINING_DATASET_ID
    test_dataset_id: str = TEST_DATASET_ID
    teams: tuple[Team, ...]
    submissions: tuple[Submission, ...]
    batches: tuple[Batch, ...]
    validation_runs: tuple[Run, ...]


class CompetitionStore:
    def __init__(self, jobs: JobStore) -> None:
        self.jobs = jobs
        with jobs.connect() as db:
            db.executescript(SCHEMA)
            for table, name, definition in (
                ("competition_state", "round_number", "INTEGER NOT NULL DEFAULT 1"),
                ("competition_state", "stage_override", "TEXT"),
                ("competition_batches", "round_number", "INTEGER NOT NULL DEFAULT 1"),
                ("competition_batches", "excluded_teams", "TEXT NOT NULL DEFAULT '[]'"),
            ):
                if name not in {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
            now = self.now()
            frozen = db.execute("SELECT frozen FROM competition_state WHERE id=1").fetchone()[0]
            end = now if frozen else now + timedelta(days=7)
            db.execute("INSERT OR IGNORE INTO competition_schedule VALUES (1, ?, ?, ?)",
                       ((now - timedelta(days=1)).isoformat(), end.isoformat(), (end + timedelta(days=7)).isoformat()))
            if frozen and not db.execute("SELECT 1 FROM competition_frozen LIMIT 1").fetchone():
                self.freeze_choices(db, now)

    def now(self) -> datetime:
        return datetime.now(UTC)

    def get_schedule(self, db) -> Schedule:
        row = db.execute("SELECT debug_start, debug_end, final_end FROM competition_schedule WHERE id=1").fetchone()
        return Schedule.model_validate(dict(row))

    def stage_at(self, schedule: Schedule, now: datetime) -> str:
        if now < schedule.debug_start:
            return "SCHEDULED"
        if now < schedule.debug_end:
            return "DEBUG"
        if now < schedule.final_end:
            return "FINAL"
        return "CLOSED"

    def current_stage(self, db, now: datetime) -> str:
        override = db.execute("SELECT stage_override FROM competition_state WHERE id=1").fetchone()[0]
        return override or self.stage_at(self.get_schedule(db), now)

    def player_access(self, team_id: UUID) -> PlayerAccess:
        with self.jobs.connect() as db:
            row = db.execute("SELECT * FROM competition_teams WHERE id=?", (str(team_id),)).fetchone()
            if row is None:
                raise CompetitionError("TEAM_NOT_FOUND", "队伍不存在", 404)
            token = secrets.token_urlsafe(32)
            db.execute("INSERT INTO demo_player_access VALUES (?, ?)",
                       (hashlib.sha256(token.encode()).hexdigest(), str(team_id)))
            return PlayerAccess(token=token, team=Team(id=row["id"], name=row["name"], created_at=row["created_at"]))

    def player_viewer(self, token: str) -> Viewer:
        with self.jobs.connect() as db:
            row = db.execute("SELECT team_id FROM demo_player_access WHERE token_hash=?",
                             (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        if row is None:
            raise CompetitionError("INVALID_PLAYER_ACCESS", "选手入口无效，请使用赛方生成的队伍入口", 403)
        return Viewer(role="player", team_id=UUID(row[0]))

    def freeze_choices(self, db, now: datetime, *, include_equal_timestamps: bool = False) -> None:
        cutoff = self.get_schedule(db).debug_end
        # An explicit cutoff is serialized after accepted submissions. Windows clocks
        # can give both transactions the same timestamp, so include those submissions.
        if include_equal_timestamps:
            cutoff += timedelta(microseconds=1)
        for team in db.execute("SELECT id FROM competition_teams"):
            selected = db.execute("SELECT s.record FROM competition_selections f JOIN submissions s ON s.id=f.submission_id WHERE f.team_id=?", (team["id"],)).fetchone()
            submission = Submission.model_validate_json(selected[0]) if selected else None
            if submission is None or submission.created_at >= cutoff:
                candidates = (Submission.model_validate_json(row[0]) for row in db.execute("SELECT record FROM submissions ORDER BY rowid DESC"))
                submission = next((item for item in candidates if str(item.team_id) == team["id"] and item.created_at < cutoff), None)
            db.execute("INSERT OR IGNORE INTO competition_frozen VALUES (?, ?, ?)",
                       (team["id"], str(submission.id) if submission else None, now.isoformat()))
            if submission:
                db.execute("INSERT INTO competition_selections VALUES (?, ?) ON CONFLICT(team_id) DO UPDATE SET submission_id=excluded.submission_id", (team["id"], str(submission.id)))
        db.execute("UPDATE competition_state SET frozen=1 WHERE id=1")

    def sync_freeze(self, db) -> None:
        if self.current_stage(db, self.now()) in ("FINAL", "CLOSED") and not db.execute("SELECT frozen FROM competition_state WHERE id=1").fetchone()[0]:
            self.freeze_choices(db, self.now())

    def update_schedule(self, schedule: Schedule) -> None:
        with self.jobs.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.sync_freeze(db)
            if db.execute("SELECT frozen FROM competition_state WHERE id=1").fetchone()[0]:
                raise CompetitionError("COMPETITION_FROZEN", "本轮已封存，请开启新一轮后配置时间")
            if schedule.debug_end <= self.now():
                raise CompetitionError("SCHEDULE_INVALID", "调试截止须晚于服务器当前时间，可使用进入最终评测按钮立即截止")
            db.execute("UPDATE competition_schedule SET debug_start=?, debug_end=?, final_end=? WHERE id=1",
                       (schedule.debug_start.isoformat(), schedule.debug_end.isoformat(), schedule.final_end.isoformat()))
            db.execute("UPDATE competition_state SET stage_override=NULL WHERE id=1")

    def enter_final(self) -> None:
        self.select_mode("final")

    def select_mode(self, mode: str) -> None:
        with self.jobs.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            now = self.now()
            state = db.execute("SELECT frozen FROM competition_state WHERE id=1").fetchone()
            if mode == "debug":
                if state[0] or self.current_stage(db, now) != "DEBUG":
                    self.open_round(db, now)
                db.execute("UPDATE competition_state SET stage_override='DEBUG' WHERE id=1")
            else:
                if not state[0]:
                    schedule = self.get_schedule(db)
                    db.execute("UPDATE competition_schedule SET debug_start=?, debug_end=?, final_end=? WHERE id=1",
                               (min(schedule.debug_start, now - timedelta(seconds=1)).isoformat(), now.isoformat(),
                                max(schedule.final_end, now + timedelta(days=7)).isoformat()))
                    self.freeze_choices(db, now, include_equal_timestamps=True)
                db.execute("UPDATE competition_state SET stage_override='FINAL' WHERE id=1")

    def ensure_open(self, db) -> None:
        if self.current_stage(db, self.now()) != "DEBUG" or db.execute("SELECT frozen FROM competition_state WHERE id = 1").fetchone()[0]:
            raise CompetitionError("COMPETITION_FROZEN", "当前处于调试期以外，策略提交、修改选择和发起调试已关闭")

    def require_debug(self) -> None:
        with self.jobs.connect() as db:
            self.ensure_open(db)

    def create_team(self, data: TeamCreate) -> Team:
        with self.jobs.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.ensure_open(db)
            if db.execute("SELECT 1 FROM competition_teams WHERE name = ?", (data.name,)).fetchone():
                raise CompetitionError("TEAM_EXISTS", "队伍名称已存在")
            team = Team(id=uuid4(), name=data.name, created_at=self.now())
            db.execute("INSERT INTO competition_teams VALUES (?, ?, ?)",
                       (str(team.id), team.name, team.created_at.isoformat()))
            return team

    def submit(self, data: CreateSubmission) -> Submission:
        with self.jobs.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.ensure_open(db)
            if data.team_id and not db.execute("SELECT 1 FROM competition_teams WHERE id = ?", (str(data.team_id),)).fetchone():
                raise CompetitionError("TEAM_NOT_FOUND", "请选择有效队伍", 404)
            submission = Submission(**data.model_dump(), id=uuid4(), created_at=self.now())
            db.execute("INSERT INTO submissions VALUES (?, ?)", (str(submission.id), submission.model_dump_json()))
            return submission

    def debug_run(self, data: CreateRun, key: str, viewer: Viewer) -> Run:
        with self.jobs.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.ensure_open(db)
            row = db.execute("SELECT record FROM submissions WHERE id=?", (str(data.submission_id),)).fetchone()
            if row is None:
                raise CompetitionError("SUBMISSION_NOT_FOUND", "策略版本不存在", 404)
            submission = Submission.model_validate_json(row[0])
            if viewer.role == "player" and (viewer.team_id is None or submission.team_id != viewer.team_id):
                raise CompetitionError("FORBIDDEN", "只能调试当前队伍的策略", 403)
            if submission.team_id and data.dataset_id != TRAINING_DATASET_ID:
                raise CompetitionError("TRAINING_DATA_REQUIRED", "调试统一使用本轮训练数据", 403)
            previous = db.execute("SELECT * FROM runs WHERE idempotency_key=?", (key,)).fetchone()
            if previous:
                if CreateRun.model_validate_json(previous["request"]) != data:
                    raise IdempotencyConflict
                return read_run(previous)
            return self.jobs.enqueue(db, data, key, DATASET_RULES[data.dataset_id], submission)

    def select(self, team_id: UUID, selection: Selection) -> None:
        with self.jobs.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.ensure_open(db)
            record = db.execute("SELECT record FROM submissions WHERE id = ?", (str(selection.submission_id),)).fetchone()
            if record is None or Submission.model_validate_json(record[0]).team_id != team_id:
                raise CompetitionError("SUBMISSION_NOT_OWNED", "最终策略必须属于当前队伍", 404)
            db.execute("INSERT INTO competition_selections VALUES (?, ?) ON CONFLICT(team_id) DO UPDATE SET submission_id=excluded.submission_id",
                       (str(team_id), str(selection.submission_id)))

    def start_batch(self, key: str) -> UUID:
        with self.jobs.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT id FROM competition_batches WHERE idempotency_key = ?", (key,)).fetchone()
            if previous:
                return UUID(previous[0])
            if self.current_stage(db, self.now()) != "FINAL":
                raise CompetitionError("NOT_FINAL_STAGE", "请在最终评测时间段由赛方统一发起测试")
            self.sync_freeze(db)
            round_number = db.execute("SELECT round_number FROM competition_state WHERE id=1").fetchone()[0]
            if db.execute("SELECT 1 FROM competition_batches WHERE round_number=?", (round_number,)).fetchone():
                raise CompetitionError("BATCH_EXISTS", "本轮已创建统一测试，请查看已有批次")
            teams = db.execute("SELECT t.id, t.name, s.record FROM competition_teams t JOIN competition_frozen f ON f.team_id=t.id LEFT JOIN submissions s ON s.id=f.submission_id ORDER BY t.name").fetchall()
            excluded = [team["name"] for team in teams if team["record"] is None]
            teams = [team for team in teams if team["record"] is not None]
            if not teams:
                raise CompetitionError("SELECTION_INCOMPLETE", "本轮没有可评测的封存策略")
            batch_id = uuid4()
            number = db.execute("SELECT COUNT(*) FROM competition_batches").fetchone()[0] + 1
            db.execute("INSERT INTO competition_batches (id, name, created_at, published_at, idempotency_key, round_number, excluded_teams) VALUES (?, ?, ?, NULL, ?, ?, ?)",
                       (str(batch_id), f"正式测试 · 第 {number:02d} 轮", self.now().isoformat(), key, round_number, json.dumps(excluded, ensure_ascii=False)))
            for team in teams:
                submission = Submission.model_validate_json(team["record"])
                run = self.jobs.enqueue(
                    db, CreateRun(submission_id=submission.id, dataset_id=TEST_DATASET_ID),
                    f"test:{batch_id}:{team['id']}", DATASET_RULES[TEST_DATASET_ID], submission,
                    kind="test", batch_id=batch_id,
                )
                db.execute("INSERT INTO competition_entries VALUES (?, ?, ?, ?)",
                           (str(batch_id), team["id"], str(submission.id), str(run.id)))
            db.execute("UPDATE competition_state SET frozen=1 WHERE id=1")
            return batch_id

    def publish(self, batch_id: UUID) -> None:
        with self.jobs.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            entries = db.execute("SELECT r.status FROM competition_entries e JOIN runs r ON r.id=e.run_id WHERE e.batch_id=?", (str(batch_id),)).fetchall()
            if not entries:
                raise CompetitionError("BATCH_NOT_FOUND", "测试批次不存在", 404)
            if any(row[0] in ("QUEUED", "RUNNING") for row in entries):
                raise CompetitionError("BATCH_INCOMPLETE", "请等待本批次所有队伍完成评测")
            db.execute("UPDATE competition_batches SET published_at=COALESCE(published_at, ?) WHERE id=?",
                       (datetime.now(UTC).isoformat(), str(batch_id)))

    def reopen(self) -> None:
        with self.jobs.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.open_round(db, self.now())
            db.execute("UPDATE competition_state SET stage_override='DEBUG' WHERE id=1")

    def open_round(self, db, now: datetime) -> None:
        active = db.execute("SELECT 1 FROM competition_entries e JOIN runs r ON r.id=e.run_id WHERE r.status IN ('QUEUED', 'RUNNING') LIMIT 1").fetchone()
        if active:
            raise CompetitionError("BATCH_RUNNING", "当前最终评测仍在运行，完成后可切回调试")
        db.execute("UPDATE competition_state SET frozen=0, round_number=round_number+1 WHERE id=1")
        db.execute("DELETE FROM competition_frozen")
        db.execute("UPDATE competition_schedule SET debug_start=?, debug_end=?, final_end=? WHERE id=1",
                   (now.isoformat(), (now + timedelta(days=7)).isoformat(), (now + timedelta(days=14)).isoformat()))

    def seed(self) -> None:
        presets = [
            ("Alpha 研究组", "多因子动量", StrategyParameters(factor="f001", top_k=3, exposure_bps=9000, rebalance_days=3), "factor-rank"),
            ("北辰量化", "低波动组合", StrategyParameters(factor="f002", top_k=4, exposure_bps=7000, rebalance_days=5), "factor-rank"),
            ("Momentum Lab", "短周期反转", StrategyParameters(factor="f003", top_k=2, exposure_bps=9500, rebalance_days=2), "factor-rank"),
            ("星河策略", "核心资产持有", StrategyParameters(exposure_bps=8000), "buy-hold"),
            ("稳健现金组", "现金基准", StrategyParameters(), "cash"),
        ]
        with self.jobs.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM competition_teams LIMIT 1").fetchone():
                return
            self.ensure_open(db)
            for team_name, name, parameters, baseline in presets:
                team_id = uuid4()
                now = self.now()
                db.execute("INSERT INTO competition_teams VALUES (?, ?, ?)", (str(team_id), team_name, now.isoformat()))
                submission = Submission(
                    id=uuid4(), team_id=team_id, name=name,
                    source=BaselineSource(kind="baseline", baseline_id=baseline, parameters=parameters), created_at=now,
                )
                db.execute("INSERT INTO submissions VALUES (?, ?)", (str(submission.id), submission.model_dump_json()))
                db.execute("INSERT INTO competition_selections VALUES (?, ?)", (str(team_id), str(submission.id)))

    def snapshot(self, viewer: Viewer | None = None) -> Competition:
        viewer = viewer or Viewer(role="organizer")
        with self.jobs.connect() as db:
            # Read a consistent queue/selection/publication view while workers commit results.
            db.execute("BEGIN IMMEDIATE")
            self.sync_freeze(db)
            now = self.now()
            schedule = self.get_schedule(db)
            stage = self.current_stage(db, now)
            mode_control = "manual" if db.execute("SELECT stage_override FROM competition_state WHERE id=1").fetchone()[0] else "schedule"
            round_number = db.execute("SELECT round_number FROM competition_state WHERE id=1").fetchone()[0]
            frozen = bool(db.execute("SELECT frozen FROM competition_state WHERE id=1").fetchone()[0])
            teams = tuple(Team(
                id=row["id"], name=row["name"], created_at=row["created_at"], selected_submission_id=row["submission_id"],
            ) for row in db.execute("SELECT t.*, f.submission_id FROM competition_teams t LEFT JOIN competition_selections f ON f.team_id=t.id ORDER BY t.created_at, t.name"))
            team_count = len(teams)
            submissions = tuple(Submission.model_validate_json(row[0]) for row in db.execute("SELECT record FROM submissions ORDER BY rowid DESC"))
            team_ids = {team.id for team in teams}
            submissions = tuple(item for item in submissions if item.team_id in team_ids)
            batches = []
            for batch in db.execute("SELECT * FROM competition_batches ORDER BY rowid DESC"):
                entries = []
                for row in db.execute("SELECT r.*, e.team_id, t.name AS team_name, s.record FROM competition_entries e JOIN runs r ON r.id=e.run_id JOIN competition_teams t ON t.id=e.team_id JOIN submissions s ON s.id=e.submission_id WHERE e.batch_id=?", (batch["id"],)):
                    result = EvaluationResult.model_validate_json(row["result"]) if row["result"] else None
                    entries.append(BatchEntry(
                        team_id=row["team_id"], team_name=row["team_name"],
                        submission=Submission.model_validate_json(row["record"]), run=read_run(row),
                        strategy_name=Submission.model_validate_json(row["record"]).name,
                        metrics=result.metrics if result else None, equity=result.equity if result else (),
                        trade_count=len(result.trades) if result else 0,
                        rejection_count=len(result.rejections) if result else 0,
                    ))
                entries.sort(key=lambda entry: (
                    entry.metrics is None,
                    -entry.metrics.net_return if entry.metrics else Decimal(0),
                    entry.metrics.max_drawdown if entry.metrics else Decimal(0), entry.team_name,
                ))
                entries = [entry.model_copy(update={"rank": index + 1 if entry.metrics else None}) for index, entry in enumerate(entries)]
                completed = sum(entry.run.status == "SUCCEEDED" for entry in entries)
                failed = sum(entry.run.status == "FAILED" for entry in entries)
                status = "RUNNING" if completed + failed < len(entries) else "COMPLETED"
                if batch["published_at"]:
                    status = "PUBLISHED"
                batches.append(Batch(
                    id=batch["id"], name=batch["name"], created_at=batch["created_at"], published_at=batch["published_at"],
                    status=status, total=len(entries), completed=completed, failed=failed, entries=tuple(entries),
                    round_number=batch["round_number"], excluded_teams=tuple(json.loads(batch["excluded_teams"])),
                ))
            validation_runs = tuple(read_run(row) for row in db.execute("SELECT * FROM runs ORDER BY rowid DESC") if read_run(row).kind == "validation" and read_run(row).submission_id in {item.id for item in submissions})
            current_batch = next((batch for batch in batches if batch.round_number == round_number), None)
            phase = "OPEN" if stage == "DEBUG" else "FROZEN"
            if frozen and current_batch:
                phase = current_batch.status
            actions = AllowedActions(
                submit=stage == "DEBUG", debug=stage == "DEBUG",
                final_test=viewer.role == "organizer" and stage == "FINAL" and current_batch is None,
                publish=viewer.role == "organizer" and current_batch is not None and current_batch.status == "COMPLETED",
                manage_schedule=viewer.role == "organizer" and not frozen,
                leaderboard=stage in ("FINAL", "CLOSED"),
            )
            if viewer.role == "player":
                teams = tuple(team for team in teams if team.id == viewer.team_id)
                submissions = tuple(item for item in submissions if item.team_id == viewer.team_id)
                own_ids = {item.id for item in submissions}
                validation_runs = tuple(item for item in validation_runs if item.submission_id in own_ids)
                batches = [batch.model_copy(update={"entries": tuple(
                    entry.model_copy(update={
                        "submission": entry.submission if entry.team_id == viewer.team_id else None,
                        "strategy_name": entry.strategy_name if entry.team_id == viewer.team_id else "已封存策略",
                    })
                    for entry in batch.entries
                ) if batch.published_at else ()}) for batch in batches]
            if not actions.leaderboard:
                batches = [batch.model_copy(update={"entries": ()}) for batch in batches]
            return Competition(
                phase=phase, stage=stage, mode_control=mode_control, team_count=team_count,
                server_time=now, schedule=schedule, round_number=round_number,
                viewer=viewer, allowed_actions=actions, teams=teams, submissions=submissions,
                batches=tuple(batches), validation_runs=validation_runs[:40],
            )
