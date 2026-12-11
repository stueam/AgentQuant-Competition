"""HTTP entry point for AgentQuant."""

import json
import os
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from . import accounts, competition, downloads, operations, reviews, uploads
from .contracts import (
    BaselineSource,
    Catalog,
    CreateRun,
    CreateSubmission,
    EquityPoint,
    ErrorResponse,
    EvaluationResult,
    Metrics,
    OrderShortfall,
    Run,
    RunAttempt,
    ReplayMarket,
    SmokeStatus,
    Submission,
    TradePage,
)
from .datasets import load_manifest
from .demo_catalog import CATALOG, DATASET_ID, RULES_VERSION
from .evaluator import MarketDataError
from .http import ApiError, IdempotencyKey, Store, request_id
from .jobs import ArchiveExecutionUnavailable, ArchiveUnavailable, IdempotencyConflict, JobStore, local_database, passed_smoke, read_run
from .replay import replay_market, trace_lines
from .strategy_package import configured_sandbox


def create_app(
    database: Path | None = None, *, allow_demo: bool | None = None, secure_cookie: bool | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.jobs = JobStore(database if database is not None else local_database(), clock)
        accounts.initialize(app.state.jobs)
        competition.initialize(app.state.jobs)
        reviews.initialize(app.state.jobs)
        uploads.initialize(app.state.jobs)
        downloads.initialize(app.state.jobs)
        app.state.clock = clock
        app.state.sandbox = configured_sandbox()
        app.state.allow_demo = allow_demo if allow_demo is not None else os.getenv("AGENTQUANT_ALLOW_DEMO", "1") == "1"
        app.state.secure_cookie = (
            secure_cookie if secure_cookie is not None else os.getenv("AGENTQUANT_SECURE_COOKIE", "0") == "1"
        )
        yield

    auth_errors = {401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}}
    app = FastAPI(title="AgentQuant", version="0.1.0", lifespan=lifespan)
    app.include_router(accounts.router, responses={**auth_errors, 404: {"model": ErrorResponse},
                                                   409: {"model": ErrorResponse}})
    app.include_router(competition.router, responses={**auth_errors, 404: {"model": ErrorResponse},
                                                      409: {"model": ErrorResponse}})
    app.include_router(reviews.router, responses={**auth_errors, 404: {"model": ErrorResponse},
                                                  409: {"model": ErrorResponse}})
    app.include_router(uploads.router, responses={**auth_errors, 404: {"model": ErrorResponse},
                                                  409: {"model": ErrorResponse}})
    app.include_router(operations.router, responses=auth_errors)
    app.include_router(downloads.router, responses={**auth_errors, 404: {"model": ErrorResponse},
                                                    409: {"model": ErrorResponse}})
    prefix = "/api/v1"
    not_found = {**auth_errors, 404: {"model": ErrorResponse}}
    result_errors = {**not_found, 409: {"model": ErrorResponse}}

    @app.exception_handler(ApiError)
    async def handle_error(request: Request, exc: ApiError) -> JSONResponse:
        body = ErrorResponse(code=exc.code, message=exc.message, request_id=request_id(request))
        return JSONResponse(
            status_code=exc.status, content=body.model_dump(mode="json"),
            headers={"X-Request-ID": str(body.request_id)},
        )

    @app.get("/healthz", include_in_schema=False)
    def health(jobs: Store) -> dict[str, str]:
        with jobs.connect() as db:
            db.execute("SELECT 1 FROM runs LIMIT 1").fetchone()
        return {"status": "ok"}

    @app.get(f"{prefix}/catalog", operation_id="getCatalog")
    def catalog() -> Catalog:
        return CATALOG

    @app.get(f"{prefix}/submissions", operation_id="listSubmissions", responses=auth_errors)
    def submissions(
        jobs: Store, team: accounts.ValidationTeam,
        offset: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
        limit: Annotated[int | None, Query(ge=1, le=100)] = None,
    ) -> list[Submission]:
        return jobs.list_submissions(team, offset=offset, limit=limit)

    @app.post(f"{prefix}/submissions", status_code=201, operation_id="createSubmission", responses={**not_found, 409: {"model": ErrorResponse}})
    def create_submission(
        data: CreateSubmission, jobs: Store, team: accounts.ValidationTeam,
    ) -> Submission:
        if isinstance(data.source, BaselineSource) and data.source.baseline_id not in {
            entry.id for entry in CATALOG.baselines
        }:
            raise ApiError(404, "BASELINE_NOT_FOUND", "该示例策略不存在")
        try:
            return jobs.create_submission(
                data, team, authorize=lambda db, now: competition.check_validation(db, team, now),
            )
        except ArchiveUnavailable:
            raise ApiError(404, "ARCHIVE_NOT_FOUND", "该策略包不存在或尚未完成校验") from None

    @app.get(f"{prefix}/submissions/{{submission_id}}", operation_id="getSubmission", responses=not_found)
    def submission_details(submission_id: UUID, jobs: Store, team: accounts.ValidationTeam) -> Submission:
        submission = jobs.get_submission(submission_id, team)
        if submission is None:
            raise ApiError(404, "SUBMISSION_NOT_FOUND", "该提交不存在")
        return submission

    @app.post(f"{prefix}/submissions/{{submission_id}}/smoke-tests", status_code=202,
              operation_id="createSmokeTest", responses={**not_found, 409: {"model": ErrorResponse}})
    def create_smoke_test(
        submission_id: UUID, request: Request, jobs: Store, current: accounts.Authenticated, key: IdempotencyKey,
    ) -> Run:
        team = accounts.require_team(current)
        if request.app.state.sandbox is None:
            raise ApiError(409, "SANDBOX_UNAVAILABLE", "策略沙箱尚未配置")
        try:
            run = jobs.create_run(
                CreateRun(submission_id=submission_id, dataset_id=DATASET_ID), key, RULES_VERSION, team,
                authorize=lambda db, now: competition.check_validation(db, team, now, quota=True),
                sandbox=request.app.state.sandbox, smoke=True, resolve_policy=competition.validation_policy,
            )
        except ArchiveExecutionUnavailable:
            raise ApiError(409, "ARCHIVE_MANIFEST_REQUIRED", "冒烟检查需要通过校验并含清单的策略 ZIP") from None
        except IdempotencyConflict:
            raise ApiError(409, "IDEMPOTENCY_CONFLICT", "相同请求标识已用于不同的请求") from None
        if run is None:
            raise ApiError(404, "SUBMISSION_NOT_FOUND", "该提交不存在")
        return run

    @app.get(f"{prefix}/smoke-tests/{{run_id}}", operation_id="getSmokeTest", responses=not_found)
    def smoke_test_status(run_id: UUID, jobs: Store, current: accounts.Authenticated) -> Run:
        entry = jobs.get_run(run_id, accounts.require_team(current), kind="smoke")
        if entry is None:
            raise ApiError(404, "RUN_NOT_FOUND", "该冒烟测试不存在")
        return entry[0]

    @app.get(f"{prefix}/submissions/{{submission_id}}/smoke-tests/latest",
             operation_id="getSubmissionSmokeStatus", responses=not_found)
    def latest_smoke(submission_id: UUID, request: Request, jobs: Store, current: accounts.Authenticated) -> SmokeStatus:
        team = accounts.require_team(current)
        submission = jobs.get_submission(submission_id, team)
        if submission is None:
            raise ApiError(404, "SUBMISSION_NOT_FOUND", "该提交不存在")
        sandbox = request.app.state.sandbox
        with jobs.connect() as db:
            row = db.execute(
                """SELECT * FROM runs WHERE team_id = ? AND submission_id = ?
                   AND json_extract(spec, '$.kind') = 'smoke' ORDER BY rowid DESC LIMIT 1""",
                (team, str(submission_id)),
            ).fetchone()
            try:
                archive = competition.ready_archive(db, submission, team, sandbox)
                passed = passed_smoke(db, submission.id, team, archive, competition.validation_policy(db)[0])
            except ApiError as error:
                if error.code != "STRATEGY_EXECUTION_UNAVAILABLE":
                    raise
                passed = False
        return SmokeStatus(configured=sandbox is not None, passed=passed, latest=read_run(row) if row else None)

    @app.post(f"{prefix}/runs", status_code=202, operation_id="createRun",
              responses={**not_found, 409: {"model": ErrorResponse}, 429: {"model": ErrorResponse}})
    def create_run(
        data: CreateRun, request: Request, jobs: Store, team: accounts.ValidationTeam,
        key: IdempotencyKey,
    ) -> Run:
        dataset_sha256 = None
        if data.dataset_id not in {entry.id for entry in CATALOG.datasets}:
            try:
                manifest = load_manifest(data.dataset_id) if team else None
            except MarketDataError as error:
                raise ApiError(503, "DATASET_UNAVAILABLE", "数据版本暂不可用") from error
            if manifest is None or manifest.partition != "validation" or not manifest.permits(team):
                raise ApiError(404, "DATASET_NOT_FOUND", "该验证数据集不存在")
            dataset_sha256 = manifest.evaluation_sha256
        try:
            run = jobs.create_run(
                data, key, RULES_VERSION, team, sandbox=request.app.state.sandbox,
                dataset_sha256=dataset_sha256, resolve_policy=competition.validation_policy if team else None,
                authorize=lambda db, now: competition.check_validation(db, team, now, quota=True),
            )
        except IdempotencyConflict:
            raise ApiError(409, "IDEMPOTENCY_CONFLICT", "相同请求标识已用于不同的请求") from None
        except ArchiveExecutionUnavailable:
            raise ApiError(409, "STRATEGY_EXECUTION_UNAVAILABLE", "请检查策略清单及已校验的 ZIP，并确认赛方已配置沙箱") from None
        if run is None:
            raise ApiError(404, "SUBMISSION_NOT_FOUND", "该提交不存在")
        return run

    @app.get(f"{prefix}/runs/{{run_id}}", operation_id="getRun", responses=not_found)
    def run_status(run_id: UUID, jobs: Store, team: accounts.ValidationTeam) -> Run:
        entry = jobs.get_run(run_id, team)
        if entry is None:
            raise ApiError(404, "RUN_NOT_FOUND", "该验证任务不存在")
        return entry[0]

    def successful_validation(run_id: UUID, jobs: JobStore, team: str) -> tuple[Run, EvaluationResult]:
        entry = jobs.get_run(run_id, team)
        if entry is None:
            raise ApiError(404, "RUN_NOT_FOUND", "该验证任务不存在")
        if entry[1] is None:
            raise ApiError(409, "RESULT_UNAVAILABLE", "该任务暂无成功结果")
        return entry[0], entry[1]

    @app.get(f"{prefix}/runs/{{run_id}}/result", operation_id="getResult", responses=result_errors)
    def run_result(run_id: UUID, jobs: Store, team: accounts.ValidationTeam) -> EvaluationResult:
        return successful_validation(run_id, jobs, team)[1]

    @app.get(f"{prefix}/runs/{{run_id}}/metrics", operation_id="getRunMetrics", responses=result_errors)
    def run_metrics(run_id: UUID, jobs: Store, team: accounts.ValidationTeam) -> Metrics:
        return run_result(run_id, jobs, team).metrics

    @app.get(f"{prefix}/runs/{{run_id}}/equity", operation_id="getRunEquity", responses=result_errors)
    def run_equity(
        run_id: UUID, jobs: Store, team: accounts.ValidationTeam,
        max_points: Annotated[int | None, Query(ge=2, le=5000)] = None,
    ) -> tuple[EquityPoint, ...]:
        equity = run_result(run_id, jobs, team).equity
        if max_points is None or len(equity) <= max_points:
            return equity
        return tuple(equity[index * (len(equity) - 1) // (max_points - 1)] for index in range(max_points))

    @app.get(f"{prefix}/runs/{{run_id}}/trades", operation_id="listRunTrades", responses=result_errors)
    def run_trades(
        run_id: UUID, jobs: Store, team: accounts.ValidationTeam,
        offset: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ) -> TradePage:
        trades = run_result(run_id, jobs, team).trades
        return TradePage(offset=offset, limit=limit, total=len(trades), items=trades[offset:offset + limit])

    @app.get(f"{prefix}/runs/{{run_id}}/result/download", operation_id="downloadRunResult", responses=result_errors,
             response_class=Response, response_model=None)
    def download_result(run_id: UUID, jobs: Store, team: accounts.ValidationTeam) -> Response:
        result = run_result(run_id, jobs, team)
        return Response(
            result.model_dump_json(), media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{run_id}.json"', "Cache-Control": "private, no-store"},
        )

    @app.get(f"{prefix}/runs/{{run_id}}/replay", operation_id="getRunReplay", responses=result_errors)
    def run_replay(run_id: UUID, jobs: Store, team: accounts.ValidationTeam) -> ReplayMarket:
        run, result = successful_validation(run_id, jobs, team)
        return replay_market(result, include_fixture=run.dataset_id in {entry.id for entry in CATALOG.datasets}, dataset_id=run.dataset_id)

    @app.get(f"{prefix}/runs/{{run_id}}/trace", operation_id="downloadRunTrace", responses=result_errors,
             response_class=StreamingResponse)
    def download_trace(run_id: UUID, jobs: Store, team: accounts.ValidationTeam) -> StreamingResponse:
        return trace_response(*successful_validation(run_id, jobs, team))

    @app.get(f"{prefix}/admin/runs/{{run_id}}/replay", operation_id="getOfficialReplay", responses=result_errors)
    def official_replay(run_id: UUID, jobs: Store, current: accounts.Authenticated) -> ReplayMarket:
        _, result = competition.successful_official_run(run_id, current, jobs)
        return replay_market(result)

    @app.get(f"{prefix}/admin/runs/{{run_id}}/trace", operation_id="downloadOfficialTrace", responses=result_errors,
             response_class=StreamingResponse)
    def official_trace(run_id: UUID, jobs: Store, current: accounts.Authenticated) -> StreamingResponse:
        return trace_response(*competition.successful_official_run(run_id, current, jobs))

    @app.get(f"{prefix}/runs/{{run_id}}/order-shortfalls", operation_id="listOrderShortfalls", responses=result_errors)
    def order_shortfalls(
        run_id: UUID, jobs: Store, team: accounts.ValidationTeam,
        offset: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ) -> tuple[OrderShortfall, ...]:
        return run_result(run_id, jobs, team).order_shortfalls[offset:offset + limit]

    @app.get(f"{prefix}/runs/{{run_id}}/attempts", operation_id="listRunAttempts", responses=not_found)
    def run_attempts(run_id: UUID, jobs: Store, team: accounts.ValidationTeam) -> list[RunAttempt]:
        run_status(run_id, jobs, team)
        return jobs.list_attempts(run_id)

    @app.get(f"{prefix}/runs/{{run_id}}/logs", operation_id="downloadRunLog", responses=not_found,
             response_class=Response, response_model=None)
    def download_log(run_id: UUID, jobs: Store, team: accounts.ValidationTeam) -> Response:
        attempts = run_attempts(run_id, jobs, team)
        payload = "".join(attempt.model_dump_json() + "\n" for attempt in attempts)
        return Response(
            payload, media_type="application/x-ndjson",
            headers={"Content-Disposition": f'attachment; filename="{run_id}.ndjson"', "Cache-Control": "private, no-store"},
        )

    return app


def trace_response(run: Run, result: EvaluationResult) -> StreamingResponse:
    return StreamingResponse(
        trace_lines(run, result), media_type="application/x-ndjson",
        headers={"Content-Disposition": f'attachment; filename="trace-{run.id}.jsonl"',
                 "Cache-Control": "private, no-store"},
    )


app = create_app()


def export_openapi(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Export the current HTTP API contract.")
    parser.add_argument("output", type=Path)
    export_openapi(parser.parse_args().output)
