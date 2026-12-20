"""SQLite persistence for submissions and the shared API/Worker queue."""

import io
import os
import sqlite3
import zipfile
from collections.abc import Callable
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from time import time
from uuid import UUID, uuid4

from .contracts import ArchiveSource, CreateRun, CreateSubmission, EvaluationResult, Run, RunAttempt, RunError, RunSpec, Submission
from .strategy_package import ArchiveRuntime, SandboxSettings, read_manifest
from .trading_rules import Rules

SCHEMA = """
CREATE TABLE IF NOT EXISTS submissions (
    id TEXT PRIMARY KEY,
    record TEXT NOT NULL,
    team_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    submission_id TEXT NOT NULL REFERENCES submissions(id),
    idempotency_key TEXT NOT NULL,
    team_id TEXT NOT NULL DEFAULT '',
    request TEXT NOT NULL,
    spec TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    lease_until REAL,
    lease_token TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    result TEXT,
    error TEXT,
    UNIQUE (team_id, idempotency_key)
);
"""


ATTEMPT_SCHEMA = """
CREATE TABLE IF NOT EXISTS run_attempts (
    run_id TEXT NOT NULL REFERENCES runs(id),
    number INTEGER NOT NULL,
    status TEXT NOT NULL,
    started_at REAL NOT NULL,
    heartbeat_at REAL NOT NULL,
    finished_at REAL,
    completed_through TEXT,
    error TEXT,
    PRIMARY KEY (run_id, number)
)
"""


class IdempotencyConflict(Exception):
    pass


class ArchiveUnavailable(Exception):
    pass


class ArchiveExecutionUnavailable(Exception):
    pass


@dataclass(frozen=True)
class Claim:
    spec: RunSpec
    token: str


class JobStore:
    def __init__(self, path: Path, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.path = path
        self.clock = clock
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            for statement in SCHEMA.strip().rstrip(";").split(";"):
                db.execute(statement)
            self.migrate_demo(db)
            db.execute(ATTEMPT_SCHEMA)
            db.execute("CREATE TABLE IF NOT EXISTS worker_processes (id TEXT PRIMARY KEY, heartbeat_at REAL NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS submissions_team ON submissions(team_id)")
            db.execute("CREATE INDEX IF NOT EXISTS runs_queue ON runs(status, created_at)")

    @staticmethod
    def migrate_demo(db: sqlite3.Connection) -> None:
        if "team_id" in {row["name"] for row in db.execute("PRAGMA table_info(runs)")}:
            return
        db.execute("ALTER TABLE submissions ADD COLUMN team_id TEXT NOT NULL DEFAULT ''")
        db.execute("ALTER TABLE runs RENAME TO demo_runs")
        db.execute(SCHEMA[SCHEMA.index("CREATE TABLE IF NOT EXISTS runs"):])
        columns = "id, submission_id, idempotency_key, request, spec, status, created_at, lease_until, lease_token, attempts, result, error"
        db.execute(f"INSERT INTO runs ({columns}) SELECT {columns} FROM demo_runs")
        db.execute("DROP TABLE demo_runs")

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            yield db

    @contextmanager
    def transaction(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def create_submission(
        self, data: CreateSubmission, team_id: str = "", *,
        authorize: Callable[[sqlite3.Connection, datetime], None] | None = None,
    ) -> Submission:
        with self.transaction() as db:
            now = self.clock()
            if authorize is not None:
                authorize(db, now)
            checksum = None
            if isinstance(data.source, ArchiveSource):
                if not team_id:
                    raise ArchiveUnavailable
                upload = db.execute(
                    """SELECT expected_sha256 FROM uploads
                       WHERE id = ? AND team_id = ? AND completed_at IS NOT NULL""",
                    (str(data.source.upload_id), team_id),
                ).fetchone()
                if upload is None:
                    raise ArchiveUnavailable
                checksum = upload["expected_sha256"]
            version = None
            if team_id:
                version = db.execute("SELECT count(*) + 1 FROM submissions WHERE team_id = ?", (team_id,)).fetchone()[0]
            item = Submission(
                **data.model_dump(), id=uuid4(), created_at=now, version=version, artifact_sha256=checksum,
            )
            db.execute(
                "INSERT INTO submissions (id, record, team_id) VALUES (?, ?, ?)",
                (str(item.id), item.model_dump_json(), team_id),
            )
        return item

    def list_submissions(self, team_id: str = "", *, offset: int = 0, limit: int | None = None) -> list[Submission]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT record FROM submissions WHERE team_id = ? ORDER BY rowid DESC LIMIT ? OFFSET ?",
                (team_id, -1 if limit is None else limit, offset),
            ).fetchall()
        return [Submission.model_validate_json(row["record"]) for row in rows]

    def get_submission(self, submission_id: UUID, team_id: str) -> Submission | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT record FROM submissions WHERE id = ? AND team_id = ?",
                (str(submission_id), team_id),
            ).fetchone()
        return Submission.model_validate_json(row["record"]) if row else None

    def create_run(
        self, data: CreateRun, key: str, rules_version: str, team_id: str = "", *,
        authorize: Callable[[sqlite3.Connection, datetime], None] | None = None,
        sandbox: SandboxSettings | None = None, smoke: bool = False,
        dataset_sha256: str | None = None,
        resolve_policy: Callable[[sqlite3.Connection], tuple[Rules | None, int]] | None = None,
    ) -> Run | None:
        with self.transaction() as db:
            previous = db.execute(
                "SELECT * FROM runs WHERE team_id = ? AND idempotency_key = ?", (team_id, key),
            ).fetchone()
            if previous:
                expected_kind = "smoke" if smoke else "validation"
                if (CreateRun.model_validate_json(previous["request"]) != data
                        or read_run(previous).kind != expected_kind):
                    raise IdempotencyConflict
                return read_run(previous)
            row = db.execute(
                "SELECT record FROM submissions WHERE id = ? AND team_id = ?",
                (str(data.submission_id), team_id),
            ).fetchone()
            if row is None:
                return None
            submission = Submission.model_validate_json(row["record"])
            rules, max_attempts = resolve_policy(db) if resolve_policy is not None else (None, 2)
            archive = None
            baseline = None
            if isinstance(submission.source, ArchiveSource):
                archive = execution_archive(db, submission, team_id, sandbox)
            elif smoke:
                raise ArchiveExecutionUnavailable
            else:
                baseline = submission.source.baseline_id
            now = self.clock()
            if authorize is not None:
                authorize(db, now)
            spec = RunSpec(
                run_id=uuid4(), submission_id=submission.id, dataset_id=data.dataset_id,
                baseline_id=baseline, rules_version=rules.version if rules else rules_version,
                archive=archive, kind="smoke" if smoke else "validation",
                dataset_sha256=dataset_sha256, trading_rules=rules, max_attempts=max_attempts,
                test_window=data.test_window,
            )
            return enqueue(db, spec, team_id, key, now)

    def get_run(
        self, run_id: UUID, team_id: str = "", *, kind: str = "validation",
    ) -> tuple[Run, EvaluationResult | None] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM runs WHERE id = ? AND team_id = ?", (str(run_id), team_id)).fetchone()
        if row is None:
            return None
        run = read_run(row)
        if run.kind != kind:
            return None
        result = EvaluationResult.model_validate_json(row["result"]) if row["result"] else None
        return run, result

    def worker_heartbeat(self, worker_id: UUID) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO worker_processes VALUES (?, ?)
                   ON CONFLICT (id) DO UPDATE SET heartbeat_at = excluded.heartbeat_at""",
                (str(worker_id), time()),
            )

    def worker_stopped(self, worker_id: UUID) -> None:
        with self.connect() as db:
            db.execute("UPDATE worker_processes SET heartbeat_at = 0 WHERE id = ?", (str(worker_id),))

    def archive_bytes(self, spec: RunSpec) -> bytes:
        archive = spec.archive
        if archive is None:
            raise ArchiveUnavailable
        with self.connect() as db:
            row = db.execute(
                """SELECT u.content FROM uploads u JOIN runs r ON r.team_id = u.team_id
                   WHERE r.id = ? AND u.id = ? AND u.expected_sha256 = ? AND u.completed_at IS NOT NULL""",
                (str(spec.run_id), archive.upload_id, archive.artifact_sha256),
            ).fetchone()
        if row is None or row["content"] is None:
            raise ArchiveUnavailable
        return row["content"]

    def claim(self, lease_seconds: float = 120) -> Claim | None:
        token = str(uuid4())
        expired = RunError(code="LEASE_EXPIRED", message="评测进程中断，重试次数已用完")
        with self.transaction() as db:
            now = time()
            db.execute(
                """UPDATE run_attempts SET status = 'EXPIRED', finished_at = ?
                   WHERE status = 'RUNNING' AND run_id IN (
                       SELECT id FROM runs WHERE status = 'RUNNING' AND lease_until <= ?
                   )""", (now, now),
            )
            db.execute(
                """UPDATE runs SET status = 'FAILED', error = ?, lease_token = NULL, lease_until = NULL
                   WHERE status = 'RUNNING' AND lease_until <= ? AND attempts >= COALESCE(json_extract(spec, '$.max_attempts'), 2)""",
                (expired.model_dump_json(), now),
            )
            row = db.execute(
                """UPDATE runs SET status = 'RUNNING', lease_token = ?, lease_until = ?, attempts = attempts + 1
                   WHERE id = (
                       SELECT id FROM runs WHERE status = 'QUEUED'
                           OR (status = 'RUNNING' AND lease_until <= ? AND attempts < COALESCE(json_extract(spec, '$.max_attempts'), 2))
                       ORDER BY created_at, id LIMIT 1
                   ) RETURNING id, spec, attempts""",
                (token, now + lease_seconds, now),
            ).fetchone()
            if row is None:
                return None
            db.execute(
                """INSERT INTO run_attempts (run_id, number, status, started_at, heartbeat_at)
                   VALUES (?, ?, 'RUNNING', ?, ?)""", (row["id"], row["attempts"], now, now),
            )
        return Claim(RunSpec.model_validate_json(row["spec"]), token)

    def heartbeat(
        self, claim: Claim, lease_seconds: float = 120, *, completed_through: date | None = None,
    ) -> bool:
        with self.transaction() as db:
            now = time()
            run = db.execute(
                """UPDATE runs SET lease_until = ?
                   WHERE id = ? AND status = 'RUNNING' AND lease_token = ? AND lease_until > ?
                   RETURNING attempts""",
                (now + lease_seconds, str(claim.spec.run_id), claim.token, now),
            ).fetchone()
            if run is None:
                return False
            db.execute(
                """UPDATE run_attempts SET heartbeat_at = ?,
                       completed_through = COALESCE(MAX(COALESCE(completed_through, ''), ?), completed_through)
                   WHERE run_id = ? AND number = ?""",
                (now, completed_through.isoformat() if completed_through else None,
                 str(claim.spec.run_id), run["attempts"]),
            )
            return True

    def list_attempts(self, run_id: UUID) -> list[RunAttempt]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM run_attempts WHERE run_id = ? ORDER BY number", (str(run_id),),
            ).fetchall()
        return [
            RunAttempt(
                number=row["number"], status=row["status"],
                started_at=datetime.fromtimestamp(row["started_at"], UTC),
                heartbeat_at=datetime.fromtimestamp(row["heartbeat_at"], UTC),
                finished_at=datetime.fromtimestamp(row["finished_at"], UTC) if row["finished_at"] is not None else None,
                completed_through=row["completed_through"],
                error=RunError.model_validate_json(row["error"]) if row["error"] else None,
            )
            for row in rows
        ]

    def finish(self, claim: Claim, outcome: EvaluationResult | RunError, *, retry: bool = False) -> bool:
        result = isinstance(outcome, EvaluationResult)
        payload = outcome.model_dump_json()
        attempt_status = "SUCCEEDED" if result else "FAILED"
        with self.transaction() as db:
            now = time()
            run = db.execute(
                """UPDATE runs
                   SET status = CASE WHEN ? AND attempts < COALESCE(json_extract(spec, '$.max_attempts'), 2) THEN 'QUEUED' ELSE ? END,
                       result = ?, error = CASE WHEN ? AND attempts < COALESCE(json_extract(spec, '$.max_attempts'), 2) THEN NULL ELSE ? END,
                       lease_token = NULL, lease_until = NULL
                   WHERE id = ? AND status = 'RUNNING' AND lease_token = ? AND lease_until > ?
                   RETURNING attempts""",
                (retry and not result, attempt_status, payload if result else None,
                 retry and not result, None if result else payload, str(claim.spec.run_id), claim.token, now),
            ).fetchone()
            if run is None:
                return False
            db.execute(
                """UPDATE run_attempts SET status = ?, finished_at = ?, error = ?
                   WHERE run_id = ? AND number = ?""",
                (attempt_status, now, None if result else payload, str(claim.spec.run_id), run["attempts"]),
            )
            return True


def execution_archive(
    db: sqlite3.Connection, submission: Submission, team_id: str, sandbox: SandboxSettings | None,
) -> ArchiveRuntime:
    if sandbox is None or not isinstance(submission.source, ArchiveSource) or submission.artifact_sha256 is None:
        raise ArchiveExecutionUnavailable
    upload = db.execute(
        "SELECT content FROM uploads WHERE id = ? AND team_id = ? AND completed_at IS NOT NULL",
        (str(submission.source.upload_id), team_id),
    ).fetchone()
    try:
        if upload is None:
            raise ValueError("missing upload")
        with zipfile.ZipFile(io.BytesIO(upload["content"])) as package:
            read_manifest(package)
    except (ValueError, KeyError, zipfile.BadZipFile):
        raise ArchiveExecutionUnavailable from None
    return ArchiveRuntime(
        upload_id=str(submission.source.upload_id), artifact_sha256=submission.artifact_sha256, sandbox=sandbox,
    )


def passed_smoke(
    db: sqlite3.Connection, submission_id: UUID, team_id: str, archive: ArchiveRuntime, rules: Rules | None,
) -> bool:
    rows = db.execute(
        """SELECT spec FROM runs WHERE team_id = ? AND submission_id = ? AND status = 'SUCCEEDED'
           AND json_extract(spec, '$.kind') = 'smoke' ORDER BY created_at DESC""",
        (team_id, str(submission_id)),
    )
    for row in rows:
        spec = RunSpec.model_validate_json(row["spec"])
        if spec.archive == archive and spec.trading_rules == rules:
            return True
    return False


def enqueue(db: sqlite3.Connection, spec: RunSpec, team_id: str, key: str, now: datetime) -> Run:
    now = now.astimezone(UTC)
    data = CreateRun(submission_id=spec.submission_id, dataset_id=spec.dataset_id, test_window=spec.test_window or "full")
    db.execute(
        """INSERT INTO runs (id, submission_id, idempotency_key, request, spec, status, created_at, team_id)
           VALUES (?, ?, ?, ?, ?, 'QUEUED', ?, ?)""",
        (str(spec.run_id), str(spec.submission_id), key, data.model_dump_json(),
         spec.model_dump_json(), now.isoformat(), team_id),
    )
    return Run(
        id=spec.run_id, submission_id=spec.submission_id, dataset_id=spec.dataset_id,
        rules_version=spec.rules_version, status="QUEUED", created_at=now, kind=spec.kind, test_window=spec.test_window or "full",
        scoring_start_date=spec.scoring_start_date,
    )


def read_run(row: sqlite3.Row) -> Run:
    spec = RunSpec.model_validate_json(row["spec"])
    return Run(
        id=spec.run_id, submission_id=spec.submission_id, dataset_id=spec.dataset_id,
        rules_version=spec.rules_version, status=row["status"], created_at=row["created_at"], kind=spec.kind,
        error=RunError.model_validate_json(row["error"]) if row["error"] else None, test_window=spec.test_window or "full",
        scoring_start_date=spec.scoring_start_date,
    )


def local_database() -> Path:
    return Path(os.environ.get("AGENTQUANT_DB", ".agentquant/local.sqlite3"))
