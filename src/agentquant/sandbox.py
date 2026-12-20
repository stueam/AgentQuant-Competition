"""Docker adapter for offline strategy execution using bounded JSON messages."""

import hashlib
import io
import os
import subprocess
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from time import monotonic
from uuid import uuid4

from pydantic import TypeAdapter

from .evaluator import StrategyDecisionError
from .sdk import Decision, Snapshot, StrategyContext
from .strategy_package import ArchiveRuntime, SandboxSettings, read_manifest

decision_adapter = TypeAdapter(Decision)


class SandboxError(RuntimeError):
    """The platform was unable to start or communicate with a sandbox."""


class StrategyTimeout(RuntimeError):
    """A strategy did not respond within its allotted time."""


class StrategyProcessError(RuntimeError):
    """The isolated strategy process exited before returning its response."""


class IsolatedStrategy:
    def __init__(self, process: subprocess.Popen, settings: SandboxSettings) -> None:
        self.process = process
        self.settings = settings
        self.run_deadline = monotonic() + settings.run_seconds
        self.received = bytearray()
        self.requests: Queue[bytes | None] = Queue(maxsize=1)
        self.responses: Queue[bytes | Exception] = Queue(maxsize=1)
        self.io_busy = False
        self.io_worker = Thread(target=self._communicate, daemon=True, name="strategy-pipes")
        self.io_worker.start()

    def exchange(self, payload: bytes, *, startup: bool = False) -> bytes:
        if len(payload) > self.settings.message_bytes:
            raise SandboxError("strategy input exceeds the configured message limit")
        remaining = min(self.run_deadline - monotonic(), self.settings.step_seconds)
        if remaining <= 0:
            raise StrategyTimeout
        self.io_busy = True
        self.requests.put_nowait(payload)
        try:
            response = self.responses.get(timeout=remaining)
        except Empty as error:
            raise StrategyTimeout from error
        self.io_busy = False
        if isinstance(response, EOFError):
            if self.process.poll() in {125, 126, 127} or startup:
                raise SandboxError("strategy container failed to initialize") from response
            raise StrategyProcessError("strategy process exited") from response
        if isinstance(response, Exception):
            raise response
        return response

    def _communicate(self) -> None:
        # Blocking subprocess pipes work on Windows and Linux. The caller
        # owns the timeouts and kills the container if an exchange stalls.
        while (payload := self.requests.get()) is not None:
            try:
                pending = memoryview(payload + b"\n")
                while pending:
                    pending = pending[os.write(self.process.stdin.fileno(), pending):]
                response = self._read_response()
            except OSError:
                response = EOFError("strategy pipe closed")
            except (EOFError, StrategyDecisionError) as error:
                response = error
            self.responses.put_nowait(response)

    def _read_response(self) -> bytes:
        maximum = self.settings.message_bytes
        while True:
            end = self.received.find(b"\n")
            if 0 <= end <= maximum:
                response = bytes(self.received[:end])
                del self.received[:end + 1]
                return response
            if len(self.received) > maximum:
                raise StrategyDecisionError("strategy output exceeds the message limit")
            chunk = os.read(self.process.stdout.fileno(), min(4096, maximum + 1 - len(self.received)))
            if not chunk:
                raise EOFError("strategy pipe closed")
            self.received.extend(chunk)

    def initialize(self, context: StrategyContext) -> None:
        if self.exchange(context.model_dump_json().encode(), startup=True) != b'{"ready":true}':
            raise StrategyProcessError("strategy initialization did not complete")

    def on_day(self, snapshot: Snapshot) -> Decision:
        # Older frozen SDK images can still consume ordinary evaluation snapshots.
        excluded = {name for name in ("phase", "orders_enabled") if name not in snapshot.model_fields_set}
        raw = self.exchange(snapshot.model_dump_json(exclude=excluded).encode())
        try:
            return decision_adapter.validate_json(raw)
        except ValueError as error:
            raise StrategyDecisionError("strategy output does not match the SDK schema") from error


@contextmanager
def open_strategy(content: bytes, runtime: ArchiveRuntime) -> Iterator[IsolatedStrategy]:
    if hashlib.sha256(content).hexdigest() != runtime.artifact_sha256:
        raise SandboxError("strategy bytes do not match the frozen artifact")
    settings = runtime.sandbox
    with tempfile.TemporaryDirectory(prefix="agentquant-strategy-") as path:
        directory = Path(path)
        directory.chmod(0o755)
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            manifest = read_manifest(archive)
            archive.extractall(directory)
        for item in directory.rglob("*"):
            item.chmod(0o755 if item.is_dir() else 0o644)

        name = f"agentquant-{uuid4().hex}"
        docker = ["docker"]
        args = [
            *docker, "run", "--rm", "--pull=never", "-i", "--name", name,
            "--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--user=65534:65534", "--ipc=none", "--log-driver=none",
            *[f"--env={key}=" for key in (
                "HTTP_PROXY", "HTTPS_PROXY", "FTP_PROXY", "ALL_PROXY", "NO_PROXY",
                "http_proxy", "https_proxy", "ftp_proxy", "all_proxy", "no_proxy",
            )],
            f"--memory={settings.memory_bytes}", f"--memory-swap={settings.memory_bytes}",
            f"--pids-limit={settings.pids}", f"--cpus={settings.cpus}",
            f"--tmpfs=/tmp:rw,noexec,nosuid,nodev,size={settings.temporary_bytes}",
            "--mount", f"type=bind,src={directory},dst=/strategy,readonly",
            "--workdir=/strategy", "--entrypoint=python", settings.image,
            "-IBu", "-m", "agentquant.sandbox_runner", manifest.entrypoint, str(settings.message_bytes),
        ]
        try:
            process = subprocess.Popen(
                args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
            )
        except OSError as error:
            raise SandboxError("could not start Docker") from error
        strategy = IsolatedStrategy(process, settings)
        try:
            yield strategy
        finally:
            try:
                if not strategy.io_busy:
                    process.stdin.close()
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                removed = subprocess.run(
                    [*docker, "rm", "--force", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=5, check=False,
                )
                if removed.returncode:
                    remaining = subprocess.run(
                        [*docker, "container", "ls", "--all", "--quiet", "--filter", f"name=^/{name}$"],
                        capture_output=True, timeout=5, check=False,
                    )
                    if remaining.returncode or remaining.stdout.strip():
                        raise SandboxError("could not confirm strategy container removal")
            finally:
                strategy.requests.put(None, timeout=1)
                strategy.io_worker.join(timeout=2)
                process.stdin.close()
                process.stdout.close()
