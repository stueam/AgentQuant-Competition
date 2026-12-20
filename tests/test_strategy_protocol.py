"""Exercise the real strategy pipes and JSON protocol without requiring Docker."""

import io
import json
import os
import subprocess
from datetime import UTC, datetime
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from agentquant import sandbox, sandbox_runner
from agentquant.evaluator import StrategyDecisionError
from agentquant.sdk import Keep, Snapshot, StrategyContext
from agentquant.strategy_package import ArchiveRuntime, SandboxSettings

SETTINGS = SandboxSettings(image="sha256:" + "a" * 64, message_bytes=512)
CONTEXT = StrategyContext(seed=42)
NOW = datetime(2026, 1, 1, tzinfo=UTC)
DAY = Snapshot(trading_date=NOW.date(), decision_at=NOW, cash=100, factors=(), eligible_assets=(), positions=())


@pytest.fixture
def package():
    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("manifest.json", '{"sdk_version":"1","entrypoint":"strategy.py"}')
        archive.writestr("strategy.py", "# test fixture")
    content = stream.getvalue()
    runtime = ArchiveRuntime(upload_id="fixture", artifact_sha256=sha256(content).hexdigest(), sandbox=SETTINGS)
    return content, runtime


@pytest.fixture
def pipes(monkeypatch):
    # Only replace the process boundary. Keep framing, buffering and thread cleanup real.
    read_in, write_in = os.pipe()
    read_out, write_out = os.pipe()
    with os.fdopen(read_in, 'rb') as requests, os.fdopen(write_out, 'wb', buffering=0) as replies:
        with os.fdopen(write_in, 'wb') as stdin, os.fdopen(read_out, 'rb') as stdout:
            process = Mock(stdin=stdin, stdout=stdout)
            process.poll.return_value = 0
            monkeypatch.setattr(sandbox.subprocess, 'Popen', Mock(return_value=process))
            yield requests, replies, process


def test_coalesced_responses_and_orderly_shutdown(package, pipes):
    requests, replies, process = pipes
    replies.write(b'{"ready":true}\n{"action":"KEEP"}\nnull\n')
    with sandbox.open_strategy(*package) as strategy:
        strategy.initialize(CONTEXT)
        assert strategy.on_day(DAY) == Keep()
        with pytest.raises(StrategyDecisionError, match='SDK schema'):
            strategy.on_day(DAY)
    assert not strategy.io_worker.is_alive()
    assert process.stdout.closed and process.stdin.closed
    legacy_snapshot = DAY.model_dump_json(exclude={"phase", "orders_enabled"})
    assert requests.read().decode().splitlines() == [
        CONTEXT.model_dump_json(), legacy_snapshot, legacy_snapshot,
    ]


def test_history_phase_and_order_permission_reach_the_isolated_strategy(package, pipes):
    requests, replies, _ = pipes
    replies.write(b'{"ready":true}\n{"action":"KEEP"}\n{"action":"KEEP"}\n')
    warmup = DAY.model_copy(update={"phase": "warmup", "orders_enabled": False})
    boundary = DAY.model_copy(update={"phase": "warmup", "orders_enabled": True})
    with sandbox.open_strategy(*package) as strategy:
        strategy.initialize(CONTEXT)
        strategy.on_day(warmup)
        strategy.on_day(boundary)
    _, first, second = map(json.loads, requests.read().decode().splitlines())
    assert (first["phase"], first["orders_enabled"]) == ("warmup", False)
    assert (second["phase"], second["orders_enabled"]) == ("warmup", True)


@pytest.mark.parametrize('startup,exit_code,error', [
    (True, 0, sandbox.SandboxError), (False, 125, sandbox.SandboxError), (False, 1, sandbox.StrategyProcessError),
])
def test_unexpected_eof(package, pipes, startup, exit_code, error):
    _, replies, process = pipes
    replies.close()
    process.poll.return_value = exit_code
    with sandbox.open_strategy(*package) as strategy, pytest.raises(error):
        strategy.exchange(b'{}', startup=startup)


def test_protocol_limits_and_initialization(package, pipes):
    _, replies, _ = pipes
    replies.write(b'{"ready":false}\n' + b'x' * (SETTINGS.message_bytes + 1))
    with sandbox.open_strategy(*package) as strategy:
        with pytest.raises(sandbox.StrategyProcessError, match='initialization'):
            strategy.initialize(CONTEXT)
        with pytest.raises(sandbox.SandboxError, match='input exceeds'):
            strategy.exchange(b'x' * (SETTINGS.message_bytes + 1))
        with pytest.raises(StrategyDecisionError, match='output exceeds'):
            strategy.exchange(b'{}')
        strategy.run_deadline = 0
        with pytest.raises(sandbox.StrategyTimeout):
            strategy.exchange(b'{}')


def test_invalid_artifact_and_unavailable_engine(package, monkeypatch):
    content, runtime = package
    start = Mock(side_effect=OSError)
    monkeypatch.setattr(sandbox.subprocess, 'Popen', start)
    with pytest.raises(sandbox.SandboxError, match='frozen artifact'), sandbox.open_strategy(b'', runtime):
        pytest.fail('invalid artifact accepted')
    start.assert_not_called()
    with pytest.raises(sandbox.SandboxError, match='start Docker'), sandbox.open_strategy(content, runtime):
        pytest.fail('unexpected startup')


def test_cleanup_reports_unconfirmed_removal(package, pipes, monkeypatch):
    _, _, process = pipes
    process.wait.side_effect = [subprocess.TimeoutExpired('docker', 2), 0]
    cleanup = Mock(side_effect=[Mock(returncode=1), Mock(returncode=0, stdout=b'container')])
    monkeypatch.setattr(sandbox.subprocess, 'run', cleanup)
    with pytest.raises(sandbox.SandboxError, match='removal'):
        with sandbox.open_strategy(*package) as strategy:
            assert strategy.io_worker.is_alive()
    process.kill.assert_called_once()
    assert cleanup.call_count == 2
    assert not strategy.io_worker.is_alive()


@pytest.fixture
def runner(tmp_path_factory, monkeypatch):
    def execute(source, messages, output):
        directory = tmp_path_factory.mktemp("strategy")
        (directory / 'strategy.py').write_text(source)
        # Give the entry point its own streams, path and module cache.
        streams = SimpleNamespace(
            argv=['runner', 'strategy.py', '512'], stdin=SimpleNamespace(buffer=io.BytesIO(messages)),
            stdout=SimpleNamespace(buffer=output), stderr=io.StringIO(), path=[], modules={},
        )
        monkeypatch.setattr(sandbox_runner, 'sys', streams)
        monkeypatch.setattr(sandbox_runner, 'Path', lambda _: directory)
        sandbox_runner.main()
    return execute


def test_runner_encodes_valid_and_invalid_decisions(runner):
    output = io.BytesIO()
    source = '''
def initialize(context):
    assert context.seed == 42
    global replies
    replies = iter([
        {'action': 'KEEP'},
        {'action': 'KEEP', 'financing_mode': 'manual', 'financing': {'action': 'BORROW', 'amount': '25.00'}},
        {'action': 'UNKNOWN'},
    ])

def on_day(snapshot):
    assert snapshot.cash == 100
    return next(replies)
'''
    messages = CONTEXT.model_dump_json() + '\n' + (DAY.model_dump_json() + '\n') * 3
    runner(source, messages.encode(), output)
    assert output.getvalue().endswith(b'\n')
    assert [json.loads(line) for line in output.getvalue().splitlines()] == [
        {'ready': True},
        {'action': 'KEEP', 'financing': None, 'financing_mode': None},
        {'action': 'KEEP', 'financing_mode': 'manual', 'financing': {'action': 'BORROW', 'amount': '25.00'}},
        None,
    ]


def test_runner_rejects_missing_newline_and_reports_initialization_failure(runner):
    output = io.BytesIO()
    with pytest.raises(ValueError, match='initialization message'):
        runner('', b'{}', output)
    assert output.getvalue() == b''
    with pytest.raises(RuntimeError, match='fixture'):
        runner('raise RuntimeError("fixture")', b'{"seed":42}\n', output)
    assert output.getvalue() == b'{"ready":false}\n'
    with pytest.raises(ValueError, match='invalid input'):
        runner('def initialize(context): pass', b'{"seed":42}\n{}', output)
    assert output.getvalue().endswith(b'{"ready":true}\n')
