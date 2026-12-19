"""Regression tests for worker failures, leases, retries and shutdown."""

from unittest.mock import Mock

import pytest

from agentquant import worker
from agentquant.contracts import CreateRun, CreateSubmission
from agentquant.demo import DATASET_ID, RULES_VERSION
from agentquant.jobs import JobStore


@pytest.fixture
def queued(tmp_path):
    jobs = JobStore(tmp_path / 'jobs.sqlite3')
    submission = jobs.create_submission(CreateSubmission(
        name='cash', source={'kind': 'baseline', 'baseline_id': 'cash'},
    ))
    job = jobs.create_run(CreateRun(submission_id=submission.id, dataset_id=DATASET_ID), 'test', RULES_VERSION)
    return jobs, job.id


@pytest.mark.parametrize('failure,code', [
    (worker.StrategyTimeout, 'STRATEGY_TIMEOUT'),
    (worker.StrategyProcessError, 'STRATEGY_CRASHED'),
    (worker.StrategyDecisionError, 'STRATEGY_OUTPUT_INVALID'),
    (worker.MarketDataError, 'DATA_FAILED'),
])
def test_permanent_errors_do_not_retry(queued, monkeypatch, failure, code):
    jobs, run_id = queued
    monkeypatch.setattr(worker.demo, 'run', Mock(side_effect=failure))
    assert worker.run_once(jobs)
    run, result = jobs.get_run(run_id)
    assert result is None
    assert run.status == 'FAILED' and run.error.code == code
    assert [a.error.code for a in jobs.list_attempts(run_id)] == [code]
    assert not worker.run_once(jobs)


def test_transient_platform_failure_retries_and_preserves_history(queued, monkeypatch):
    jobs, run_id = queued
    with monkeypatch.context() as patch:
        patch.setattr(worker.demo, 'run', Mock(side_effect=RuntimeError))
        assert worker.run_once(jobs)
    assert jobs.get_run(run_id)[0].status == 'QUEUED'
    assert worker.run_once(jobs)
    first, second = jobs.list_attempts(run_id)
    assert first.error.code == 'PLATFORM_FAILED'
    assert second.status == 'SUCCEEDED'
    assert jobs.get_run(run_id)[1].trades == ()


def test_lease_loss_prevents_stale_result_write(queued, monkeypatch):
    jobs, run_id = queued
    finish = Mock(wraps=jobs.finish)
    monkeypatch.setattr(jobs, 'finish', finish)
    monkeypatch.setattr(jobs, 'heartbeat', Mock(return_value=False))
    assert worker.run_once(jobs)
    finish.assert_not_called()
    assert jobs.get_run(run_id)[0].status == 'RUNNING'


def test_worker_shutdown_unregisters_liveness(tmp_path, monkeypatch):
    jobs = JobStore(tmp_path / 'jobs.sqlite3')
    stopped = Mock(wraps=jobs.worker_stopped)
    monkeypatch.setattr(jobs, 'worker_stopped', stopped)
    monkeypatch.setattr(worker, 'JobStore', Mock(return_value=jobs))
    monkeypatch.setattr(worker, 'local_database', lambda: jobs.path)
    monkeypatch.setattr('sys.argv', ['worker'])
    monkeypatch.setattr(worker, 'sleep', Mock(side_effect=KeyboardInterrupt))
    worker.main()
    stopped.assert_called_once()
    with jobs.connect() as db:
        assert not db.execute('SELECT 1 FROM worker_processes WHERE heartbeat_at > 0').fetchone()
