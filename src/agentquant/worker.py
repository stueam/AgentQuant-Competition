"""Persisted evaluation worker for trusted baselines and isolated strategies."""

import argparse
import logging
from datetime import date
from threading import Event, Thread
from time import sleep
from uuid import uuid4

from . import demo
from .contracts import RunError
from .evaluator import MarketDataError, StrategyDecisionError, evaluate
from .jobs import Claim, JobStore, local_database
from .sandbox import StrategyProcessError, StrategyTimeout, open_strategy

logger = logging.getLogger(__name__)


class LeaseLost(Exception):
    pass


def _renew_lease(jobs: JobStore, claim: Claim, stop: Event, lost_lease: Event) -> None:
    while not stop.wait(30):
        try:
            if jobs.heartbeat(claim):
                continue
        except Exception:
            logger.exception("Heartbeat failed for run %s", claim.spec.run_id)
        lost_lease.set()
        return


def run_once(jobs: JobStore) -> bool:
    claim = jobs.claim()
    if claim is None:
        return False
    stop = Event()
    lost_lease = Event()

    def progress(day: date) -> None:
        if lost_lease.is_set() or not jobs.heartbeat(claim, completed_through=day):
            raise LeaseLost

    heartbeat = Thread(target=_renew_lease, args=(jobs, claim, stop, lost_lease), daemon=True)
    heartbeat.start()
    retry = False
    try:
        spec = claim.spec
        if spec.archive is None:
            outcome = demo.run(spec, on_progress=progress)
        else:
            dataset = demo.dataset_for(spec)
            with open_strategy(jobs.archive_bytes(spec), spec.archive) as strategy:
                outcome = evaluate(dataset, strategy, demo.rules_for(spec), spec.seed, on_progress=progress,
                                   scoring_start_date=spec.scoring_start_date)
    except LeaseLost:
        logger.warning("Run %s lost its lease", claim.spec.run_id)
        return True
    except StrategyTimeout:
        outcome = RunError(code="STRATEGY_TIMEOUT", message="策略执行超时")
    except StrategyProcessError:
        outcome = RunError(code="STRATEGY_CRASHED", message="策略进程异常退出")
    except MarketDataError:
        logger.exception("Data validation failed for run %s", claim.spec.run_id)
        outcome = RunError(code="DATA_FAILED", message="评测数据未通过校验")
    except StrategyDecisionError:
        logger.exception("Invalid strategy decision for run %s", claim.spec.run_id)
        outcome = RunError(code="STRATEGY_OUTPUT_INVALID", message="策略输出不符合规则")
    except Exception:
        logger.exception("Evaluation failed for run %s", claim.spec.run_id)
        outcome = RunError(code="PLATFORM_FAILED", message="评测平台执行失败")
        retry = True
    finally:
        stop.set()
        heartbeat.join()
    if jobs.finish(claim, outcome, retry=retry):
        logger.info("Finished run %s", claim.spec.run_id)
    else:
        logger.warning("Run %s lost its lease", claim.spec.run_id)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the AgentQuant local evaluation worker.")
    parser.add_argument("--once", action="store_true", help="Process at most one task and exit.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    jobs = JobStore(local_database())
    if args.once:
        run_once(jobs)
        return
    worker_id = uuid4()
    stop = Event()

    def report_liveness() -> None:
        while not stop.is_set():
            try:
                jobs.worker_heartbeat(worker_id)
            except Exception:
                logger.exception("Worker %s heartbeat could not be stored", worker_id)
            stop.wait(10)

    heartbeat = Thread(target=report_liveness, daemon=True)
    heartbeat.start()
    logger.info("Listening for evaluation jobs as %s", worker_id)
    try:
        while True:
            if not run_once(jobs):
                sleep(0.5)
    except KeyboardInterrupt:
        logger.info("Worker stopped")
    finally:
        stop.set()
        heartbeat.join()
        jobs.worker_stopped(worker_id)


if __name__ == "__main__":
    main()
