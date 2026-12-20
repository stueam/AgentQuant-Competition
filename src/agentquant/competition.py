"""Race schedule, frozen entries and official evaluation batches."""

from datetime import date, UTC, datetime, time, timedelta, timezone
from hashlib import sha256
from sqlite3 import Connection, Row
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from pydantic import AwareDatetime, Field, ValidationError, model_validator

from .accounts import Authenticated, Session, require_captain, require_role, require_team
from .contracts import ArchiveSource, CatalogEntry, EvaluationResult, Run, RunSpec, Submission
from .datasets import DatasetId, DatasetManifest, QualityReport, demo_factor_package, load_manifest, published_manifests, read_object
from .demo import load_dataset, months_before
from .evaluator import MarketDataError
from .demo_catalog import CATALOG, DATASET_ID, OFFICIAL_DATASET_ID, RULES_VERSION, dataset_bytes
from .http import ApiError, Store
from .jobs import ArchiveExecutionUnavailable, JobStore, enqueue, execution_archive, read_run
from .scoring import DEMO_SCORING, ScoringRules
from .sdk import Contract
from .strategy_package import ArchiveRuntime, SandboxSettings
from .trading_rules import Rules

COMPETITION_ID = "track-2"
TIMEZONE = timezone(timedelta(hours=8))
MARKET_CLOSE = time(15)
router = APIRouter(prefix="/api/v1", tags=["competition"])

SCHEMA = """
CREATE TABLE IF NOT EXISTS competition_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    record TEXT NOT NULL,
    frozen_at TEXT
);
CREATE TABLE IF NOT EXISTS final_selections (
    team_id TEXT PRIMARY KEY REFERENCES teams(id),
    submission_id TEXT NOT NULL REFERENCES submissions(id),
    revision INTEGER NOT NULL,
    archive_runtime TEXT
);
CREATE TABLE IF NOT EXISTS freeze_records (
    team_id TEXT PRIMARY KEY REFERENCES teams(id),
    receipt TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS freeze_missing (
    team_id TEXT PRIMARY KEY REFERENCES teams(id)
);
CREATE TABLE IF NOT EXISTS official_batches (
    id TEXT PRIMARY KEY,
    competition_id TEXT NOT NULL,
    dataset_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    dataset_id TEXT NOT NULL,
    supersedes TEXT UNIQUE REFERENCES official_batches(id),
    reason TEXT
);
CREATE TABLE IF NOT EXISTS official_runs (
    run_id TEXT PRIMARY KEY REFERENCES runs(id),
    batch_id TEXT NOT NULL REFERENCES official_batches(id),
    team_id TEXT NOT NULL REFERENCES teams(id),
    attempt INTEGER NOT NULL,
    UNIQUE (batch_id, team_id, attempt)
);
CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY,
    actor_id TEXT NOT NULL REFERENCES users(id),
    action TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    detail TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_team_date ON runs(team_id, created_at);
"""


class CompetitionSettings(Contract):
    validation_deadline: AwareDatetime
    official_ready_at: AwareDatetime
    daily_validation_limit: Annotated[int, Field(strict=True, ge=1, le=1000)]
    max_worker_attempts: Annotated[int, Field(strict=True, ge=1, le=10)] = 2
    quant_weight_bps: Annotated[int, Field(strict=True, ge=1, lt=10_000)]
    trading_rules: Rules | None = None
    official_dataset_id: DatasetId = OFFICIAL_DATASET_ID
    official_first_date: date | None = None
    official_last_date: date | None = None
    official_trading_dates: Annotated[tuple[date, ...], Field(min_length=2)] | None = None
    official_input_trading_dates: Annotated[tuple[date, ...], Field(min_length=3)] | None = None
    official_last_decision_at: AwareDatetime | None = None
    report_deadline: AwareDatetime | None = None
    report_supplement_deadline: AwareDatetime | None = None
    scoring_rules: ScoringRules | None = None

    @model_validator(mode="after")
    def validate_dates(self):
        if self.official_ready_at < self.validation_deadline:
            raise ValueError("official_ready_at must be on or after validation_deadline")
        if self.report_deadline is not None and self.report_deadline < self.validation_deadline:
            raise ValueError("report deadline must not precede the validation deadline")
        if self.report_supplement_deadline is not None and (
            self.report_deadline is None or self.report_supplement_deadline <= self.report_deadline
        ):
            raise ValueError("the supplementary deadline must follow the report deadline")
        if self.official_dataset_id != OFFICIAL_DATASET_ID:
            self._check_official_rules()
            self._check_official_window()
        elif self.official_input_trading_dates is not None:
            raise ValueError("the short official rehearsal fixture cannot supply a year of history")
        return self

    def _check_official_rules(self) -> None:
        if self.trading_rules is None or not self.trading_rules.version.strip() or self.trading_rules.version == RULES_VERSION:
            raise ValueError("registered official datasets require versioned trading rules")
        if self.scoring_rules is None or not self.scoring_rules.version.strip() or self.scoring_rules.version == DEMO_SCORING.version:
            raise ValueError("registered official datasets require versioned scoring rules")
        if self.report_deadline is None:
            raise ValueError("registered official datasets require an approved report deadline")

    def _check_official_window(self) -> None:
        if self.official_first_date is None or self.official_last_date is None:
            raise ValueError("registered official datasets require approved trading-date boundaries")
        if not self.validation_deadline.astimezone(TIMEZONE).date() < self.official_first_date <= self.official_last_date:
            raise ValueError("the official window must follow the validation deadline")
        if self.official_last_date > self.official_ready_at.astimezone(TIMEZONE).date():
            raise ValueError("official data cannot be ready before the last trading date")
        if self.official_trading_dates is not None:
            dates = self.official_trading_dates
            if dates != tuple(sorted(set(dates))) or (dates[0], dates[-1]) != (self.official_first_date, self.official_last_date):
                raise ValueError("official trading dates must be unique, ordered, and match the approved boundaries")
        if self.official_input_trading_dates is not None:
            self._check_input_window()
        if self.official_last_decision_at is not None:
            self._check_decision_cutoff(self.official_last_date, self.official_last_decision_at)

    def _check_input_window(self) -> None:
        dates = self.official_input_trading_dates
        end = self.official_last_date
        if dates != tuple(sorted(set(dates))) or dates[-1] != end:
            raise ValueError("official input dates must be ordered and end at the approved test cutoff")
        input_boundary = months_before(end, 12)
        if not input_boundary < dates[0] <= months_before(end, 11):
            raise ValueError("official input calendar must cover the trailing twelve months")
        scoring_dates = tuple(day for day in dates if day > months_before(end, 1))
        if len(scoring_dates) < 2 or scoring_dates != self.official_trading_dates:
            raise ValueError("official trading dates must be exactly the last month of the approved input calendar")

    def _check_decision_cutoff(self, last_date: date, cutoff: datetime) -> None:
        market_close = datetime.combine(last_date, MARKET_CLOSE, TIMEZONE)
        if (cutoff.astimezone(TIMEZONE).date() != last_date
                or cutoff < market_close):
            raise ValueError("last-day decision cutoff must be on the final trading date at or after market close")
        if self.official_ready_at < cutoff:
            raise ValueError("official data cannot be ready before the approved last-day decision cutoff")


class CompetitionConfiguration(CompetitionSettings):
    official_dataset_id: DatasetId

    @model_validator(mode="after")
    def require_official_calendar(self):
        if self.official_dataset_id == DATASET_ID:
            raise ValueError("the validation fixture cannot be used as official data")
        if self.official_dataset_id != OFFICIAL_DATASET_ID and (
            self.official_trading_dates is None or self.official_last_decision_at is None
        ):
            raise ValueError("registered official datasets require the full trading calendar and last-day decision cutoff")
        return self


class OfficialCalendarInput(Contract):
    official_trading_dates: Annotated[tuple[date, ...], Field(min_length=2)]
    official_last_decision_at: AwareDatetime
    official_ready_at: AwareDatetime | None = None


class CompetitionState(Contract):
    id: str = COMPETITION_ID
    server_time: datetime
    phase: Literal["unconfigured", "validation", "awaiting_freeze", "frozen", "official_ready", "evaluating", "published"]
    rules_version: str = RULES_VERSION
    settings: CompetitionSettings | None
    allowed_actions: tuple[str, ...] = ()


class SelectionInput(Contract):
    submission_id: UUID
    revision: Annotated[int, Field(strict=True, ge=0)]


class Selection(SelectionInput):
    team_id: UUID


class FreezeReceipt(Selection):
    frozen_at: datetime
    baseline_id: str | None = None
    archive: ArchiveRuntime | None = None
    rules_version: str
    trading_rules: Rules | None = None
    quant_weight_bps: int | None = None
    scoring_version: str = DEMO_SCORING.version
    max_worker_attempts: int = 2
    seed: int = 0
    scoring_start_date: date | None = None


class FreezeSummary(Contract):
    frozen_at: datetime
    entries: int
    missing_selection: tuple[UUID, ...] = ()


class OfficialRun(Contract):
    team_id: UUID
    attempt: int
    run: Run


class OfficialBatch(Contract):
    id: UUID
    dataset_id: str = OFFICIAL_DATASET_ID
    dataset_sha256: str
    created_at: datetime
    supersedes: UUID | None = None
    reason: str | None = None
    runs: list[OfficialRun]


class RetryInput(Contract):
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class CorrectionInput(RetryInput):
    dataset_id: DatasetId
    supersedes: UUID


def initialize(jobs: JobStore) -> None:
    with jobs.connect() as db:
        db.executescript(SCHEMA)
    with jobs.connect() as db:
        db.execute("PRAGMA foreign_keys = OFF")
        db.execute("BEGIN IMMEDIATE")
        batch_columns = {row["name"] for row in db.execute("PRAGMA table_info(official_batches)")}
        if "supersedes" not in batch_columns:
            table = SCHEMA.partition("CREATE TABLE IF NOT EXISTS official_batches")[2].partition(";")[0]
            db.execute("CREATE TABLE replacement_batches" + table)
            db.execute(
                """INSERT INTO replacement_batches (id, competition_id, dataset_sha256, created_at, dataset_id)
                   SELECT id, competition_id, dataset_sha256, created_at, ? FROM official_batches""",
                (OFFICIAL_DATASET_ID,),
            )
            db.execute("DROP TABLE official_batches")
            db.execute("ALTER TABLE replacement_batches RENAME TO official_batches")
            if db.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("official batch migration would invalidate references")
        db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS first_official_batch ON official_batches(competition_id) WHERE supersedes IS NULL",
        )
        columns = {row["name"] for row in db.execute("PRAGMA table_info(final_selections)")}
        if "archive_runtime" not in columns:
            db.execute("ALTER TABLE final_selections ADD COLUMN archive_runtime TEXT")


def audit(db: Connection, actor_id: UUID, action: str, resource: str, now: datetime, detail: str = "") -> None:
    db.execute(
        "INSERT INTO audit_events (actor_id, action, resource_id, detail, created_at) VALUES (?, ?, ?, ?, ?)",
        (str(actor_id), action, resource, detail, now.isoformat()),
    )


def ensure_competition(competition_id: str) -> None:
    if competition_id != COMPETITION_ID:
        raise ApiError(404, "COMPETITION_NOT_FOUND", "该赛事不存在")


def read_settings(db: Connection) -> tuple[CompetitionSettings | None, str | None]:
    row = db.execute("SELECT record, frozen_at FROM competition_settings WHERE id = 1").fetchone()
    return (CompetitionSettings.model_validate_json(row["record"]), row["frozen_at"]) if row else (None, None)


def check_validation(db: Connection, team_id: str, now: datetime, *, quota: bool = False) -> None:
    if not team_id:
        return
    settings, frozen = read_settings(db)
    if frozen or (settings and now >= settings.validation_deadline):
        raise ApiError(409, "VALIDATION_CLOSED", "验证提交已截止")
    if quota:
        day = now.astimezone(TIMEZONE).date()
        start = datetime.combine(day, time.min, TIMEZONE).astimezone(UTC)
        count = db.execute(
            "SELECT count(*) FROM runs WHERE team_id = ? AND created_at >= ? AND created_at < ?",
            (team_id, start.isoformat(), (start + timedelta(days=1)).isoformat()),
        ).fetchone()[0]
        limit = settings.daily_validation_limit if settings else 20
        if count >= limit:
            raise ApiError(429, "VALIDATION_LIMIT", "本队今日的验证额度已用完")


def latest_batch(db: Connection) -> Row | None:
    return db.execute(
        "SELECT * FROM official_batches WHERE competition_id = ? ORDER BY rowid DESC LIMIT 1",
        (COMPETITION_ID,),
    ).fetchone()


def batch_published(db: Connection, batch_id: str | None = None) -> bool:
    if batch_id is None:
        latest = latest_batch(db)
        if latest is None:
            return False
        batch_id = latest["id"]
    return db.execute(
        """SELECT 1 FROM leaderboards WHERE published_at IS NOT NULL
           AND json_extract(snapshot, '$.batch_id') = ?""", (batch_id,),
    ).fetchone() is not None


def competition_state(db: Connection, now: datetime) -> CompetitionState:
    settings, frozen = read_settings(db)
    if settings is None:
        phase = "unconfigured"
    elif now < settings.validation_deadline:
        phase = "validation"
    elif frozen is None:
        phase = "awaiting_freeze"
    elif now < settings.official_ready_at:
        phase = "frozen"
    elif batch_published(db):
        phase = "published"
    elif db.execute("SELECT 1 FROM official_batches").fetchone():
        phase = "evaluating"
    else:
        phase = "official_ready"
    actions = {
        "unconfigured": ("validate", "configure"),
        "validation": ("validate", "select_final"),
        "awaiting_freeze": ("freeze",),
        "frozen": (),
        "official_ready": ("create_official_batch",),
        "evaluating": ("review", "publish"),
        "published": ("view_leaderboard",),
    }
    return CompetitionState(
        server_time=now, phase=phase, settings=settings, allowed_actions=actions[phase],
        rules_version=settings.trading_rules.version if settings and settings.trading_rules else RULES_VERSION,
    )


def validation_policy(db: Connection) -> tuple[Rules | None, int]:
    settings, _ = read_settings(db)
    if settings is None:
        return None, 2
    return settings.trading_rules, settings.max_worker_attempts


@router.get("/competitions/{competition_id}", operation_id="getCompetition")
def get_competition(competition_id: str, request: Request, jobs: Store) -> CompetitionState:
    ensure_competition(competition_id)
    with jobs.connect() as db:
        return competition_state(db, request.app.state.clock())


@router.put("/admin/competitions/{competition_id}", operation_id="configureCompetition")
def configure(competition_id: str, data: CompetitionConfiguration, current: Authenticated,
              request: Request, jobs: Store) -> CompetitionState:
    ensure_competition(competition_id)
    organizer = require_role(current, "organizer")
    with jobs.transaction() as db:
        now = request.app.state.clock()
        if data.validation_deadline <= now:
            raise ApiError(409, "DEADLINE_PASSED", "验证截止时间须晚于当前时间")
        saved = db.execute(
            "INSERT INTO competition_settings (id, record) VALUES (1, ?) ON CONFLICT(id) DO NOTHING",
            (data.model_dump_json(),),
        ).rowcount
        if not saved:
            raise ApiError(409, "SETTINGS_LOCKED", "赛事配置已生效")
        audit(db, organizer.id, "configure", competition_id, now, data.model_dump_json())
        return competition_state(db, now)


@router.put("/admin/competitions/{competition_id}/official-calendar", operation_id="completeOfficialCalendar")
def complete_official_calendar(competition_id: str, data: OfficialCalendarInput, current: Authenticated,
                              request: Request, jobs: Store) -> CompetitionState:
    ensure_competition(competition_id)
    organizer = require_role(current, "organizer")
    with jobs.transaction() as db:
        settings, _ = read_settings(db)
        if settings is None or settings.official_dataset_id in {DATASET_ID, OFFICIAL_DATASET_ID}:
            raise ApiError(409, "OFFICIAL_CONFIG_REQUIRED", "需要已有的正式赛事配置")
        supplied = {
            "official_trading_dates": data.official_trading_dates,
            "official_last_decision_at": data.official_last_decision_at,
        }
        for name, value in supplied.items():
            previous = getattr(settings, name)
            if previous is not None and previous != value:
                raise ApiError(409, "SETTINGS_LOCKED", "已生效的正式日历和决策时间不能修改")
        ready = data.official_ready_at or settings.official_ready_at
        if ready < settings.official_ready_at:
            raise ApiError(409, "SETTINGS_LOCKED", "补录不能提前正式数据就绪时间")
        values = {**settings.model_dump(), **supplied, "official_ready_at": ready}
        try:
            completed = CompetitionConfiguration.model_validate(values)
        except ValidationError:
            raise ApiError(422, "OFFICIAL_CALENDAR_INVALID", "请核对完整交易日历、末日收盘后决策时间和数据就绪时间") from None
        if completed.model_dump() == settings.model_dump():
            return competition_state(db, request.app.state.clock())
        if (settings.official_trading_dates is not None and settings.official_last_decision_at is not None
                or db.execute("SELECT 1 FROM official_batches LIMIT 1").fetchone()):
            raise ApiError(409, "SETTINGS_LOCKED", "仅支持在首次正式批次前补齐旧配置的缺失字段")
        db.execute("UPDATE competition_settings SET record = ? WHERE id = 1", (completed.model_dump_json(),))
        now = request.app.state.clock()
        audit(db, organizer.id, "complete_official_calendar", competition_id, now, data.model_dump_json())
        return competition_state(db, now)


@router.get("/competitions/{competition_id}/datasets", operation_id="listDatasets")
def list_datasets(competition_id: str, current: Authenticated,
                  partition: Literal["training", "validation"] | None = None) -> tuple[CatalogEntry, ...]:
    ensure_competition(competition_id)
    team = require_team(current)
    try:
        bundled = () if partition == "training" else CATALOG.datasets
        return bundled + tuple(
            CatalogEntry(id=item.id, name=item.name) for item in published_manifests(team)
            if partition is None or item.partition == partition
        )
    except MarketDataError as error:
        raise ApiError(503, "DATASET_UNAVAILABLE", "数据目录暂不可用") from error


def authorize_dataset_download(dataset_id: str, current: Session) -> DatasetManifest | None:
    team = require_team(current)
    if dataset_id == DATASET_ID:
        return None
    try:
        manifest = load_manifest(dataset_id)
    except MarketDataError as error:
        raise ApiError(503, "DATASET_UNAVAILABLE", "数据版本暂不可用") from error
    if manifest is None or manifest.public_sha256 is None or not manifest.permits(team):
        raise ApiError(404, "DATASET_NOT_FOUND", "该数据集不存在")
    return manifest


@router.get("/competitions/{competition_id}/datasets/{dataset_id}/download", operation_id="downloadDataset",
            response_class=Response, responses={200: {"content": {"application/json": {}}}})
def download_dataset(competition_id: str, dataset_id: str, current: Authenticated) -> Response:
    ensure_competition(competition_id)
    manifest = authorize_dataset_download(dataset_id, current)
    try:
        if manifest is None:
            content = demo_factor_package().model_dump_json().encode()
        else:
            content = read_object(manifest.public_sha256)
    except MarketDataError as error:
        raise ApiError(503, "DATASET_UNAVAILABLE", "数据版本暂不可用") from error
    return Response(
        content, media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{dataset_id}.json"', "Cache-Control": "private, no-store"},
    )

@router.get("/competitions/{competition_id}/final-selection", operation_id="getFinalSelection")
def get_selection(competition_id: str, current: Authenticated, jobs: Store) -> Selection:
    ensure_competition(competition_id)
    team_id = require_team(current)
    with jobs.connect() as db:
        row = db.execute("SELECT team_id, submission_id, revision FROM final_selections WHERE team_id = ?", (team_id,)).fetchone()
    if row is None:
        raise ApiError(404, "SELECTION_NOT_FOUND", "本队尚未选择最终版本")
    return Selection.model_validate(dict(row))


def ready_archive(
    db: Connection, submission: Submission, team_id: str, sandbox: SandboxSettings | None,
) -> ArchiveRuntime:
    try:
        return execution_archive(db, submission, team_id, sandbox)
    except ArchiveExecutionUnavailable:
        raise ApiError(409, "STRATEGY_EXECUTION_UNAVAILABLE", "请检查策略清单及已校验的 ZIP，并确认赛方已配置沙箱") from None


@router.put("/competitions/{competition_id}/final-selection", operation_id="setFinalSelection")
def set_selection(competition_id: str, data: SelectionInput, current: Authenticated,
                  request: Request, jobs: Store) -> Selection:
    ensure_competition(competition_id)
    team_id = require_team(current)
    with jobs.transaction() as db:
        require_captain(db, team_id, current.identity.id)
        now = request.app.state.clock()
        check_validation(db, team_id, now)
        submission = db.execute(
            "SELECT record FROM submissions WHERE id = ? AND team_id = ?", (str(data.submission_id), team_id),
        ).fetchone()
        if submission is None:
            raise ApiError(404, "SUBMISSION_NOT_FOUND", "该提交不存在")
        selected = Submission.model_validate_json(submission["record"])
        archive = (
            ready_archive(db, selected, team_id, request.app.state.sandbox)
            if isinstance(selected.source, ArchiveSource) else None
        )
        row = db.execute("SELECT revision FROM final_selections WHERE team_id = ?", (team_id,)).fetchone()
        revision = row["revision"] if row else 0
        if revision != data.revision:
            raise ApiError(409, "SELECTION_CONFLICT", "选择已更新，请重新读取版本")
        db.execute(
            """INSERT INTO final_selections (team_id, submission_id, revision, archive_runtime)
               VALUES (?, ?, ?, ?) ON CONFLICT(team_id) DO UPDATE SET submission_id = excluded.submission_id,
               revision = excluded.revision, archive_runtime = excluded.archive_runtime""",
            (team_id, str(data.submission_id), revision + 1, archive.model_dump_json() if archive else None),
        )
        return Selection(team_id=team_id, submission_id=data.submission_id, revision=revision + 1)


def freeze_summary(db: Connection, frozen_at: datetime | str) -> FreezeSummary:
    entries = db.execute("SELECT count(*) FROM freeze_records").fetchone()[0]
    missing = db.execute(
        "SELECT team_id FROM freeze_missing ORDER BY team_id",
    )
    return FreezeSummary(frozen_at=frozen_at, entries=entries, missing_selection=tuple(row["team_id"] for row in missing))


def _build_freeze_receipt(row: Row, settings: CompetitionSettings, now: datetime) -> FreezeReceipt:
    submission = Submission.model_validate_json(row["record"])
    baseline = None
    archive = None
    if isinstance(submission.source, ArchiveSource):
        if not row["archive_runtime"]:
            raise ApiError(409, "STRATEGY_EXECUTION_UNAVAILABLE", "最终提交缺少已锁定的沙箱运行环境")
        archive = ArchiveRuntime.model_validate_json(row["archive_runtime"])
    else:
        baseline = submission.source.baseline_id
    return FreezeReceipt(
        team_id=row["team_id"], submission_id=submission.id, revision=row["revision"],
        frozen_at=now, baseline_id=baseline, archive=archive,
        rules_version=settings.trading_rules.version if settings.trading_rules else RULES_VERSION,
        trading_rules=settings.trading_rules, quant_weight_bps=settings.quant_weight_bps,
        scoring_version=settings.scoring_rules.version if settings.scoring_rules else DEMO_SCORING.version,
        max_worker_attempts=settings.max_worker_attempts,
        scoring_start_date=settings.official_first_date if settings.official_input_trading_dates else None,
    )


@router.post("/admin/competitions/{competition_id}/freeze", operation_id="freezeCompetition")
def freeze(competition_id: str, current: Authenticated, request: Request, jobs: Store) -> FreezeSummary:
    ensure_competition(competition_id)
    organizer = require_role(current, "organizer")
    with jobs.transaction() as db:
        settings, frozen = read_settings(db)
        if frozen:
            return freeze_summary(db, frozen)
        now = request.app.state.clock()
        if not settings or now < settings.validation_deadline:
            raise ApiError(409, "FREEZE_NOT_DUE", "验证截止前无法封榜")
        rows = db.execute(
            """SELECT f.*, s.record FROM final_selections f JOIN submissions s ON f.submission_id = s.id
               ORDER BY f.team_id""",
        ).fetchall()
        for row in rows:
            receipt = _build_freeze_receipt(row, settings, now)
            db.execute("INSERT INTO freeze_records VALUES (?, ?)", (row["team_id"], receipt.model_dump_json()))
        db.execute("INSERT INTO freeze_missing SELECT id FROM teams WHERE id NOT IN (SELECT team_id FROM freeze_records)")
        db.execute("UPDATE competition_settings SET frozen_at = ? WHERE id = 1", (now.isoformat(),))
        audit(db, organizer.id, "freeze", competition_id, now, str(len(rows)))
        return freeze_summary(db, now)


@router.get("/competitions/{competition_id}/freeze-receipt", operation_id="getFreezeReceipt")
def freeze_receipt(competition_id: str, current: Authenticated, jobs: Store) -> FreezeReceipt:
    ensure_competition(competition_id)
    team_id = require_team(current)
    with jobs.connect() as db:
        row = db.execute("SELECT receipt FROM freeze_records WHERE team_id = ?", (team_id,)).fetchone()
    if row is None:
        raise ApiError(404, "FREEZE_RECEIPT_NOT_FOUND", "本队暂无冻结回执")
    return FreezeReceipt.model_validate_json(row["receipt"])


def batch_response(db: Connection, batch) -> OfficialBatch:
    rows = db.execute(
        """SELECT r.*, o.attempt FROM official_runs o JOIN runs r ON r.id = o.run_id
           WHERE o.batch_id = ? ORDER BY o.team_id, o.attempt""",
        (batch["id"],),
    ).fetchall()
    return OfficialBatch(
        id=batch["id"], dataset_id=batch["dataset_id"], dataset_sha256=batch["dataset_sha256"],
        created_at=batch["created_at"], supersedes=batch["supersedes"], reason=batch["reason"],
        runs=[OfficialRun(team_id=row["team_id"], attempt=row["attempt"], run=read_run(row)) for row in rows],
    )


def verified_official_hash(dataset_id: str, settings: CompetitionSettings, now: datetime) -> str:
    try:
        input_dates = settings.official_input_trading_dates or settings.official_trading_dates
        if dataset_id == OFFICIAL_DATASET_ID:
            checksum = sha256(dataset_bytes(dataset_id)).hexdigest()
        else:
            manifest = load_manifest(dataset_id)
            if (manifest is None or manifest.partition != "official" or not manifest.evaluation_sha256
                    or manifest.trading_dates != input_dates
                    or settings.official_last_decision_at is None
                    or now < max(settings.official_ready_at, settings.official_last_decision_at)):
                raise MarketDataError("official manifest does not match the approved schedule")
            if any(batch.arrived_at > now for batch in manifest.source_batches):
                raise MarketDataError("official source batches have not all arrived")
            report = QualityReport.model_validate_json(read_object(manifest.quality_report_sha256))
            if report.dataset_id != dataset_id:
                raise MarketDataError("quality report does not match the official version")
            checksum = manifest.evaluation_sha256
        dataset = load_dataset(dataset_id, checksum)
        if dataset_id != OFFICIAL_DATASET_ID and (
            tuple(day.trading_date for day in dataset.days) != input_dates
            or dataset.days[-1].decision_at != settings.official_last_decision_at
        ):
            raise MarketDataError("official snapshot does not match the approved calendar and final cutoff")
        return checksum
    except (MarketDataError, ValidationError) as error:
        raise ApiError(409, "OFFICIAL_DATA_NOT_READY", "正式快照或质量报告未通过核验") from error


def start_official_batch(
    db: Connection, settings: CompetitionSettings, dataset_id: str, now: datetime, organizer: UUID,
    correction: CorrectionInput | None = None,
) -> OfficialBatch:
    receipts = db.execute("SELECT receipt FROM freeze_records ORDER BY team_id").fetchall()
    if not receipts:
        raise ApiError(409, "NO_FROZEN_ENTRIES", "没有已冻结的参赛提交")
    dataset_hash = verified_official_hash(dataset_id, settings, now)
    batch_id = str(uuid4())
    batch = db.execute(
        """INSERT INTO official_batches (id, competition_id, dataset_sha256, created_at, dataset_id, supersedes, reason)
           VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING *""",
        (batch_id, COMPETITION_ID, dataset_hash, now.isoformat(), dataset_id,
         str(correction.supersedes) if correction else None, correction.reason if correction else None),
    ).fetchone()
    for row in receipts:
        receipt = FreezeReceipt.model_validate_json(row["receipt"])
        spec = RunSpec(
            run_id=uuid4(), submission_id=receipt.submission_id, baseline_id=receipt.baseline_id, archive=receipt.archive,
            dataset_id=dataset_id, dataset_sha256=dataset_hash, rules_version=receipt.rules_version,
            trading_rules=receipt.trading_rules, max_attempts=receipt.max_worker_attempts,
            seed=receipt.seed, kind="official",
            scoring_start_date=receipt.scoring_start_date,
        )
        run = enqueue(db, spec, str(receipt.team_id), str(uuid4()), now)
        db.execute("INSERT INTO official_runs VALUES (?, ?, ?, 1)", (str(run.id), batch_id, str(receipt.team_id)))
    if correction:
        audit(db, organizer, "correct_official_data", batch_id, now, correction.model_dump_json())
    else:
        audit(db, organizer, "start_official_batch", batch_id, now, dataset_hash)
    return batch_response(db, batch)


@router.post("/admin/official-runs", status_code=202, operation_id="createOfficialBatch")
def create_batch(current: Authenticated, request: Request, jobs: Store) -> OfficialBatch:
    organizer = require_role(current, "organizer")
    with jobs.transaction() as db:
        previous = db.execute(
            "SELECT * FROM official_batches WHERE competition_id = ? AND supersedes IS NULL", (COMPETITION_ID,),
        ).fetchone()
        if previous:
            return batch_response(db, previous)
        settings, frozen = read_settings(db)
        now = request.app.state.clock()
        if not frozen or settings is None or now < settings.official_ready_at:
            raise ApiError(409, "OFFICIAL_NOT_READY", "封榜和正式数据窗口完成后才能创建正式批次")
        return start_official_batch(db, settings, settings.official_dataset_id, now, organizer.id)


@router.post("/admin/official-runs/corrections", status_code=202, operation_id="correctOfficialBatch")
def correct_batch(data: CorrectionInput, current: Authenticated, request: Request, jobs: Store) -> OfficialBatch:
    organizer = require_role(current, "organizer")
    with jobs.transaction() as db:
        existing = db.execute(
            "SELECT * FROM official_batches WHERE supersedes = ?", (str(data.supersedes),),
        ).fetchone()
        if existing and existing["dataset_id"] == data.dataset_id and existing["reason"] == data.reason:
            return batch_response(db, existing)
        previous = latest_batch(db)
        if previous is None or previous["id"] != str(data.supersedes):
            raise ApiError(409, "OFFICIAL_BATCH_STALE", "请基于当前正式批次发起更正")
        settings, _ = read_settings(db)
        if (settings is None or previous["dataset_id"] == data.dataset_id
                or data.dataset_id in {DATASET_ID, OFFICIAL_DATASET_ID}):
            raise ApiError(409, "CORRECTION_DATASET_REQUIRED", "更正需要新的正式数据版本")
        return start_official_batch(db, settings, data.dataset_id, request.app.state.clock(), organizer.id, data)


@router.get("/admin/official-runs/{batch_id}", operation_id="getOfficialBatch")
def get_batch(batch_id: UUID, current: Authenticated, jobs: Store) -> OfficialBatch:
    require_role(current, "organizer")
    with jobs.connect() as db:
        batch = db.execute("SELECT * FROM official_batches WHERE id = ?", (str(batch_id),)).fetchone()
        if batch is None:
            raise ApiError(404, "BATCH_NOT_FOUND", "该正式批次不存在")
        return batch_response(db, batch)


@router.get("/admin/runs/{run_id}/result", operation_id="getOfficialResult")
def official_result(run_id: UUID, current: Authenticated, jobs: Store) -> EvaluationResult:
    return successful_official_run(run_id, current, jobs)[1]


def successful_official_run(run_id: UUID, current: Session, jobs: JobStore) -> tuple[Run, EvaluationResult]:
    require_role(current, "organizer")
    with jobs.connect() as db:
        row = db.execute(
            "SELECT r.* FROM runs r JOIN official_runs o ON o.run_id = r.id WHERE r.id = ?", (str(run_id),),
        ).fetchone()
    if row is None:
        raise ApiError(404, "RUN_NOT_FOUND", "该正式任务不存在")
    if row["result"] is None:
        raise ApiError(409, "RESULT_UNAVAILABLE", "该任务暂无成功结果")
    return read_run(row), EvaluationResult.model_validate_json(row["result"])


@router.post("/admin/runs/{run_id}/retry", status_code=202, operation_id="retryOfficialRun")
def retry(run_id: UUID, data: RetryInput, current: Authenticated, request: Request, jobs: Store) -> OfficialRun:
    organizer = require_role(current, "organizer")
    with jobs.transaction() as db:
        previous = db.execute(
            """SELECT o.*, r.spec, r.status FROM official_runs o JOIN runs r ON r.id = o.run_id
               WHERE o.run_id = ?""",
            (str(run_id),),
        ).fetchone()
        if previous is None:
            raise ApiError(404, "RUN_NOT_FOUND", "该正式任务不存在")
        attempt = previous["attempt"] + 1
        existing = db.execute(
            """SELECT r.* FROM official_runs o JOIN runs r ON r.id = o.run_id
               WHERE o.batch_id = ? AND o.team_id = ? AND o.attempt = ?""",
            (previous["batch_id"], previous["team_id"], attempt),
        ).fetchone()
        if existing:
            return OfficialRun(team_id=previous["team_id"], attempt=attempt, run=read_run(existing))
        if previous["status"] != "FAILED":
            raise ApiError(409, "RETRY_NOT_ALLOWED", "仅失败的正式任务可重跑")
        if batch_published(db, previous["batch_id"]):
            raise ApiError(409, "LEADERBOARD_LOCKED", "榜单已发布，正式评测已锁定")
        spec = RunSpec.model_validate_json(previous["spec"]).model_copy(update={"run_id": uuid4()})
        now = request.app.state.clock()
        run = enqueue(db, spec, previous["team_id"], str(uuid4()), now)
        db.execute(
            "INSERT INTO official_runs VALUES (?, ?, ?, ?)",
            (str(run.id), previous["batch_id"], previous["team_id"], attempt),
        )
        audit(db, organizer.id, "retry_official_run", str(run.id), now, data.reason)
        return OfficialRun(team_id=previous["team_id"], attempt=attempt, run=run)
