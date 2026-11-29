"""HTTP adapter for the first local vertical slice."""

import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import JSONResponse, Response

from .contracts import Catalog, CreateRun, CreateSubmission, EvaluationResult, ReplayDay, ReplayMarket, ReplayQuote, Run, RunError, Submission
from .demo import load_dataset
from .evaluator import fingerprint
from .competition import (
    Competition, CompetitionError, CompetitionStore, EvaluateRequest, EvaluateResponse,
    ModeSelection, PlayerAccess, PlayerAccessRequest, Schedule, Selection, Team, TeamCreate, Viewer,
)
from .demo_catalog import CATALOG, DATASET_RULES, TEST_DATASET_ID, TRAINING_DATASET_ID
from .jobs import IdempotencyConflict, JobStore, local_database


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        self.status = status
        self.body = RunError(code=code, message=message)


def job_store(request: Request) -> JobStore:
    return request.app.state.jobs


def create_app(database: Path | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.jobs = JobStore(database if database is not None else local_database())
        app.state.competition = CompetitionStore(app.state.jobs)
        yield

    app = FastAPI(title="AgentQuant", version="0.1.0", lifespan=lifespan)
    store = Annotated[JobStore, Depends(job_store)]
    prefix = "/api/v1"
    not_found = {404: {"model": RunError}}

    @app.exception_handler(ApiError)
    async def handle_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content=exc.body.model_dump())

    @app.exception_handler(CompetitionError)
    async def competition_error(request: Request, exc: CompetitionError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content={"code": exc.code, "message": str(exc)})

    def competition_store(request: Request) -> CompetitionStore:
        return request.app.state.competition

    competition = Annotated[CompetitionStore, Depends(competition_store)]

    def demo_viewer(
        service: competition,
        role: Annotated[Literal["player", "organizer"], Header(alias="X-Demo-Role")] = "player",
        demo_team_id: Annotated[UUID | None, Header(alias="X-Demo-Team")] = None,
        player_token: Annotated[str | None, Header(alias="X-Demo-Access", max_length=256)] = None,
    ) -> Viewer:
        if player_token:
            viewer = service.player_viewer(player_token)
            if demo_team_id is not None and demo_team_id != viewer.team_id:
                raise ApiError(403, "TEAM_LOCKED", "选手入口已绑定队伍，无法切换其他队伍")
            return viewer
        if role == "player" and demo_team_id is not None:
            raise ApiError(403, "PLAYER_ACCESS_REQUIRED", "请使用赛方生成的选手入口")
        return Viewer(role=role, team_id=demo_team_id)

    identity = Annotated[Viewer, Depends(demo_viewer)]

    def require_organizer(viewer: Viewer) -> None:
        if viewer.role != "organizer":
            raise ApiError(403, "ORGANIZER_REQUIRED", "此操作由赛方统一执行")

    def checked_run(run_id: UUID, jobs: JobStore, viewer: Viewer):
        entry = jobs.get_run(run_id)
        if entry is None:
            raise ApiError(404, "RUN_NOT_FOUND", "该任务不存在")
        if viewer.role == "player":
            submissions = {item.id: item for item in jobs.list_submissions()}
            submission = submissions.get(entry[0].submission_id)
            if viewer.team_id is None or submission is None or submission.team_id != viewer.team_id:
                raise ApiError(403, "FORBIDDEN", "只能查看当前队伍的任务和 trace")
            if entry[0].kind == "test":
                with jobs.connect() as db:
                    batch = db.execute("SELECT published_at FROM competition_batches WHERE id=?", (str(entry[0].batch_id),)).fetchone()
                if batch is None or batch[0] is None:
                    raise ApiError(403, "RESULT_NOT_PUBLISHED", "最终评测结果待赛方发布后开放")
        return entry

    @app.get(f"{prefix}/competition", operation_id="getCompetition")
    def get_competition(service: competition, viewer: identity) -> Competition:
        return service.snapshot(viewer)

    @app.put(f"{prefix}/competition/mode", operation_id="setEvaluationMode")
    def set_mode(data: ModeSelection, service: competition, viewer: identity) -> Competition:
        require_organizer(viewer)
        service.select_mode(data.mode)
        return service.snapshot(viewer)

    @app.post(f"{prefix}/demo/player-access", operation_id="createPlayerAccess")
    def create_player_access(data: PlayerAccessRequest, service: competition, viewer: identity) -> PlayerAccess:
        require_organizer(viewer)
        return service.player_access(data.team_id)

    @app.post(f"{prefix}/competition/demo", operation_id="seedCompetition")
    def seed_competition(service: competition, viewer: identity) -> Competition:
        require_organizer(viewer)
        service.seed()
        return service.snapshot(viewer)

    @app.post(f"{prefix}/teams", status_code=201, operation_id="createTeam")
    def create_team(data: TeamCreate, service: competition, viewer: identity) -> Team:
        require_organizer(viewer)
        return service.create_team(data)

    @app.put(f"{prefix}/teams/{{team_id}}/final-selection", operation_id="selectFinal")
    def select_final(team_id: UUID, data: Selection, service: competition, viewer: identity) -> Competition:
        if viewer.role == "player" and viewer.team_id != team_id:
            raise ApiError(403, "FORBIDDEN", "只能修改当前队伍的最终选择")
        service.select(team_id, data)
        return service.snapshot(viewer)

    @app.post(f"{prefix}/competition/batches", status_code=202, operation_id="startTestBatch")
    def start_test_batch(service: competition, viewer: identity, key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=100)]) -> Competition:
        require_organizer(viewer)
        service.start_batch(key)
        return service.snapshot(viewer)

    @app.post(f"{prefix}/competition/evaluate", status_code=202, operation_id="evaluateCompetition")
    def evaluate_competition(data: EvaluateRequest, service: competition, viewer: identity,
                            key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=100)]) -> EvaluateResponse:
        stage = service.snapshot(viewer).stage
        if stage == "DEBUG":
            if data.submission_id is None:
                raise ApiError(422, "SUBMISSION_REQUIRED", "请选择要调试的策略版本")
            try:
                run = service.debug_run(CreateRun(submission_id=data.submission_id, dataset_id=TRAINING_DATASET_ID), key, viewer)
            except IdempotencyConflict:
                raise ApiError(409, "IDEMPOTENCY_CONFLICT", "相同请求标识已用于不同的请求") from None
            return EvaluateResponse(kind="debug", run=run)
        require_organizer(viewer)
        if data.submission_id is not None:
            raise ApiError(422, "FROZEN_BATCH_REQUIRED", "最终评测从已封存清单统一运行")
        return EvaluateResponse(kind="final", batch_id=service.start_batch(key))

    @app.put(f"{prefix}/competition/schedule", operation_id="setCompetitionSchedule")
    def set_schedule(data: Schedule, service: competition, viewer: identity) -> Competition:
        require_organizer(viewer)
        service.update_schedule(data)
        return service.snapshot(viewer)

    @app.post(f"{prefix}/competition/finalize", operation_id="enterFinalStage")
    def enter_final_stage(service: competition, viewer: identity) -> Competition:
        require_organizer(viewer)
        service.enter_final()
        return service.snapshot(viewer)

    @app.post(f"{prefix}/competition/batches/{{batch_id}}/publish", operation_id="publishBatch")
    def publish_batch(batch_id: UUID, service: competition, viewer: identity) -> Competition:
        require_organizer(viewer)
        service.publish(batch_id)
        return service.snapshot(viewer)

    @app.post(f"{prefix}/competition/reopen", operation_id="reopenCompetition")
    def reopen_competition(service: competition, viewer: identity) -> Competition:
        require_organizer(viewer)
        service.reopen()
        return service.snapshot(viewer)

    @app.get(f"{prefix}/catalog", operation_id="getCatalog")
    def catalog() -> Catalog:
        return CATALOG

    @app.get(f"{prefix}/submissions", operation_id="listSubmissions")
    def submissions(jobs: store, viewer: identity) -> list[Submission]:
        return [item for item in jobs.list_submissions() if viewer.role == "organizer" or viewer.team_id is not None and item.team_id == viewer.team_id]

    @app.post(f"{prefix}/submissions", status_code=201, operation_id="createSubmission", responses=not_found)
    def create_submission(data: CreateSubmission, jobs: store, service: competition, viewer: identity) -> Submission:
        if data.source.baseline_id not in {entry.id for entry in CATALOG.baselines}:
            raise ApiError(404, "BASELINE_NOT_FOUND", "该示例策略不存在")
        if viewer.role == "player" and (viewer.team_id is None or viewer.team_id != data.team_id):
            raise ApiError(403, "FORBIDDEN", "只能为当前队伍提交策略")
        return service.submit(data)

    @app.post(f"{prefix}/runs", status_code=202, operation_id="createRun",
              responses={**not_found, 409: {"model": RunError}})
    def create_run(
        data: CreateRun, jobs: store, service: competition, viewer: identity,
        key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=100)],
    ) -> Run:
        if data.dataset_id not in DATASET_RULES:
            raise ApiError(404, "DATASET_NOT_FOUND", "该样例数据集不存在")
        if data.dataset_id == TEST_DATASET_ID:
            raise ApiError(403, "TEST_BATCH_REQUIRED", "测试集统一从封存批次发起评测")
        try:
            run = service.debug_run(data, key, viewer)
        except IdempotencyConflict:
            raise ApiError(409, "IDEMPOTENCY_CONFLICT", "相同请求标识已用于不同的请求") from None
        if run is None:
            raise ApiError(404, "SUBMISSION_NOT_FOUND", "该提交不存在")
        return run

    @app.get(f"{prefix}/runs/{{run_id}}", operation_id="getRun", responses=not_found)
    def run_status(run_id: UUID, jobs: store, viewer: identity) -> Run:
        entry = checked_run(run_id, jobs, viewer)
        return entry[0]

    @app.get(f"{prefix}/runs/{{run_id}}/result", operation_id="getResult",
             responses={**not_found, 409: {"model": RunError}})
    def run_result(run_id: UUID, jobs: store, viewer: identity) -> EvaluationResult:
        entry = checked_run(run_id, jobs, viewer)
        if entry[1] is None:
            raise ApiError(409, "RESULT_UNAVAILABLE", "该任务暂无成功结果")
        return entry[1]

    @app.get(f"{prefix}/runs/{{run_id}}/replay", operation_id="getReplay",
             responses={**not_found, 409: {"model": RunError}})
    def replay_market(run_id: UUID, jobs: store, viewer: identity) -> ReplayMarket:
        run, result = checked_run(run_id, jobs, viewer)
        if result is None:
            raise ApiError(409, "RESULT_UNAVAILABLE", "评测完成后可查看回放")
        dataset = load_dataset(run.dataset_id)
        if result.metadata is None or fingerprint(dataset) != result.metadata.dataset_sha256:
            raise ApiError(409, "REPLAY_DATA_MISMATCH", "行情版本与评测记录不一致，暂不能回放")
        return ReplayMarket(dataset_id=run.dataset_id, days=tuple(
            ReplayDay(trading_date=day.trading_date, quotes=tuple(
                ReplayQuote(asset_id=row.asset_id, open=row.open, close=row.close, suspended=row.suspended)
                for row in day.market
            )) for day in dataset.days
        ))

    @app.get(f"{prefix}/runs/{{run_id}}/trace", operation_id="downloadTrace", response_class=Response)
    def trace(run_id: UUID, jobs: store, viewer: identity) -> Response:
        run, result = checked_run(run_id, jobs, viewer)
        if run.status not in ("SUCCEEDED", "FAILED"):
            raise ApiError(409, "TRACE_NOT_READY", "任务完成后可导出 trace")
        spec = jobs.get_spec(run_id)
        events = [{"type": "RUN", "run": run.model_dump(mode="json"), "spec": spec.model_dump(mode="json")}]
        if result:
            events.append({"type": "METADATA", "metadata": result.metadata.model_dump(mode="json") if result.metadata else None})
            for point in result.equity:
                day = point.trading_date
                for kind, records in (("TRADE", result.trades), ("REJECTION", result.rejections), ("ACCOUNT", result.accounts), ("DECISION", result.decisions)):
                    events.extend({"type": kind, **item.model_dump(mode="json")} for item in records if item.trading_date == day)
            events.append({"type": "METRICS", **result.metrics.model_dump(mode="json")})
        else:
            events.append({"type": "ERROR", **run.error.model_dump(mode="json")})
        encoded = "\n".join(json.dumps(event, ensure_ascii=False) for event in events) + "\n"
        return Response(encoded, media_type="application/x-ndjson", headers={"Content-Disposition": f'attachment; filename="trace-{run_id}.jsonl"'})

    return app


app = create_app()


def export_openapi(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Export the current HTTP API contract.")
    parser.add_argument("output", type=Path)
    export_openapi(parser.parse_args().output)
