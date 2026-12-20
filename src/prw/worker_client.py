"""Qt-free supervisor for one worker process.

The CLI and the tests use this module. The workbench uses
``prw.ui.worker_bridge``, which speaks the same protocol. The default
executor stays the Qt thread. This module does not import PySide6.

A cooperative cancel is the worker's ``cancelled`` event. A process that
dies, or that is still alive after the grace period, is a failed run whose
parameter blob records ``reason`` ``worker_terminated``.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from queue import Empty, Queue
from typing import Any, Literal

from prw.provenance import AlgorithmRun
from prw.review import (
    RankRequest,
    ReviewFailure,
    ReviewSession,
    stopped_rank_run,
)
from prw.worker.jobs import (
    AssembleJob,
    ExportJob,
    RecognizeJob,
    assemble_job_from_view,
    export_job_from_view,
    params_from_request,
    rebuild_session,
)
from prw.worker.protocol import (
    PROTOCOL_VERSION,
    WORKER_TERMINATED,
    ProtocolError,
    decode_records,
    dumps,
    loads,
    stderr_is_ids_and_hashes,
)

GRACE_PERIOD_S = 2.0

type WorkerEvent = Literal["result", "failure", "cancelled"]


@dataclass(frozen=True, slots=True)
class WorkerResult:
    """One finished worker job. A success carries the rebuilt session."""

    event: WorkerEvent
    session: ReviewSession | None = None
    failure: ReviewFailure | None = None
    run: AlgorithmRun | None = None
    records: tuple[object, ...] = ()
    reason: str | None = None
    stage: str | None = None
    stderr: str = ""

    def join_ids(self) -> tuple[uuid.UUID, ...]:
        """Join ids in the result records. Empty when the rank did not finish."""
        from prw.joins import JoinHypothesis

        return tuple(
            item.id for item in self.records if isinstance(item, JoinHypothesis)
        )


def worker_command() -> list[str]:
    """How every parent starts the worker, on every OS."""
    return [sys.executable, "-m", "prw.worker"]


def terminated_run(request: RankRequest) -> AlgorithmRun:
    """Failed run for a worker that did not finish the protocol.

    Regular files are hashed here. A path that is not a regular file
    contributes no hash, because its bytes were not read.
    """
    import hashlib

    hashes: list[str] = []
    for image in request.images:
        path = image.path
        if not path.is_file():
            continue
        hashes.append("sha256:" + hashlib.sha256(path.read_bytes()).hexdigest())
    return stopped_rank_run(
        request,
        status="failed",
        stage="unfinished",
        source_hashes=hashes,
        decoder_name="unreached",
        decoder_version="0",
        reason=WORKER_TERMINATED,
    )


class WorkerClient:
    """One subprocess. ``run_rank`` is synchronous and runs off a UI thread."""

    def __init__(self, *, grace_period: float = GRACE_PERIOD_S) -> None:
        if isinstance(grace_period, bool) or not isinstance(grace_period, int | float):
            raise TypeError("The grace period is a number of seconds.")
        if grace_period < 0:
            raise ValueError("The grace period is zero or positive.")
        self.grace_period = float(grace_period)

    def run_rank(
        self,
        request: RankRequest,
        *,
        cancel_on_stage: str | None = None,
        kill_on_stage: str | None = None,
        timeout: float | None = None,
    ) -> WorkerResult:
        """Spawn a worker, run ``rank``, and return when the job finishes.

        ``cancel_on_stage`` sends ``{cancel: id}`` when that progress stage
        is announced. ``kill_on_stage`` waits until that stage has started,
        sends cancel, and kills the process if it is still alive when the
        grace period ends. ``timeout`` is a caller's deadline in seconds.
        When it expires first, the child is killed and the run is
        ``worker_terminated``. ``None`` waits until the protocol ends.
        """
        if timeout is not None and (
            isinstance(timeout, bool) or not isinstance(timeout, int | float)
        ):
            raise TypeError("The worker timeout is a number of seconds.")
        if timeout is not None and timeout < 0:
            raise ValueError("The worker timeout is zero or positive.")
        job_id = str(uuid.uuid4())
        command = worker_command()
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        assert process.stdin is not None
        assert process.stdout is not None
        assert process.stderr is not None
        stderr_text: list[str] = []

        def _read_stderr() -> None:
            stderr_text.append(process.stderr.read() if process.stderr else "")

        stderr_thread = threading.Thread(target=_read_stderr, daemon=True)
        stderr_thread.start()
        lines: Queue[str | None] = Queue()

        def _read_stdout() -> None:
            assert process.stdout is not None
            for line in process.stdout:
                lines.put(line)
            lines.put(None)

        threading.Thread(target=_read_stdout, daemon=True).start()
        process.stdin.write(
            dumps(
                {
                    "id": job_id,
                    "job": "rank",
                    "params": params_from_request(request),
                    "v": PROTOCOL_VERSION,
                }
            )
            + "\n"
        )
        process.stdin.flush()
        kill_at: float | None = None
        killed = False
        terminal: dict[str, Any] | None = None
        saw_exit = False
        deadline = None if timeout is None else time.monotonic() + timeout
        while terminal is None and not killed:
            if deadline is not None and time.monotonic() >= deadline:
                if process.poll() is None:
                    process.kill()
                killed = True
                break
            try:
                line = lines.get(timeout=0.05)
            except Empty:
                if (
                    kill_at is not None
                    and time.monotonic() >= kill_at
                    and process.poll() is None
                ):
                    process.kill()
                    killed = True
                    kill_at = None
                if process.poll() is not None:
                    if saw_exit:
                        break
                    saw_exit = True
                continue
            if line is None:
                break
            try:
                message = loads(line)
            except ProtocolError as exc:
                process.kill()
                _finish(process)
                raise ProtocolError(str(exc)) from exc
            event = message.get("event")
            if (
                event == "progress"
                and message.get("stage") == kill_on_stage
                and kill_at is None
            ):
                # The child is inside the stage-boundary listen. Cancel, then
                # kill when the grace period ends. Grace zero kills now, while
                # that listen is still running, so the child does not finish
                # the protocol.
                _write_cancel(process, job_id)
                kill_at = time.monotonic() + self.grace_period
                if self.grace_period == 0 and process.poll() is None:
                    process.kill()
                    killed = True
            elif event == "progress" and message.get("stage") == cancel_on_stage:
                _write_cancel(process, job_id)
            elif event in {"result", "failure", "cancelled"}:
                terminal = message
        if process.poll() is None:
            process.stdin.close()
            try:
                process.wait(timeout=max(self.grace_period, 2.0))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2.0)
        stderr_thread.join(timeout=2.0)
        stderr = "".join(stderr_text)
        if not stderr_is_ids_and_hashes(stderr):
            raise ProtocolError(
                "stderr carries a job id and an optional sha256 digest."
            )
        if terminal is None or killed:
            return WorkerResult(
                event="failure",
                run=terminated_run(request),
                reason=WORKER_TERMINATED,
                stderr=stderr,
            )
        return result_from_message(terminal, stderr)

    def run_assemble(
        self,
        params: Mapping[str, Any],
        *,
        timeout: float | None = None,
    ) -> AssembleJob:
        """Spawn a worker, run ``assemble``, and return when the job finishes."""
        if timeout is not None and (
            isinstance(timeout, bool) or not isinstance(timeout, int | float)
        ):
            raise TypeError("The worker timeout is a number of seconds.")
        if timeout is not None and timeout < 0:
            raise ValueError("The worker timeout is zero or positive.")
        job_id = str(uuid.uuid4())
        process = subprocess.Popen(
            worker_command(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        assert process.stdin is not None
        assert process.stdout is not None
        assert process.stderr is not None
        stderr_text: list[str] = []

        def _read_stderr() -> None:
            stderr_text.append(process.stderr.read() if process.stderr else "")

        stderr_thread = threading.Thread(target=_read_stderr, daemon=True)
        stderr_thread.start()
        lines: Queue[str | None] = Queue()

        def _read_stdout() -> None:
            assert process.stdout is not None
            for line in process.stdout:
                lines.put(line)
            lines.put(None)

        threading.Thread(target=_read_stdout, daemon=True).start()
        process.stdin.write(
            dumps(
                {
                    "id": job_id,
                    "job": "assemble",
                    "params": dict(params),
                    "v": PROTOCOL_VERSION,
                }
            )
            + "\n"
        )
        process.stdin.flush()
        terminal: dict[str, Any] | None = None
        saw_exit = False
        killed = False
        deadline = None if timeout is None else time.monotonic() + timeout
        while terminal is None and not killed:
            if deadline is not None and time.monotonic() >= deadline:
                if process.poll() is None:
                    process.kill()
                killed = True
                break
            try:
                line = lines.get(timeout=0.05)
            except Empty:
                if process.poll() is not None:
                    if saw_exit:
                        break
                    saw_exit = True
                continue
            if line is None:
                break
            try:
                message = loads(line)
            except ProtocolError as exc:
                process.kill()
                _finish(process)
                raise ProtocolError(str(exc)) from exc
            if message.get("event") in {"result", "failure", "cancelled"}:
                terminal = message
        if process.poll() is None:
            process.stdin.close()
            try:
                process.wait(timeout=max(self.grace_period, 2.0))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2.0)
        stderr_thread.join(timeout=2.0)
        stderr = "".join(stderr_text)
        if not stderr_is_ids_and_hashes(stderr):
            raise ProtocolError(
                "stderr carries a job id and an optional sha256 digest."
            )
        if terminal is None or killed:
            return AssembleJob(event="failure", reason=WORKER_TERMINATED)
        return assemble_result_from_message(terminal, stderr)

    def run_export(
        self,
        params: Mapping[str, Any],
        *,
        timeout: float | None = None,
    ) -> ExportJob:
        """Spawn a worker, run ``export``, and return when the job finishes."""
        if timeout is not None and (
            isinstance(timeout, bool) or not isinstance(timeout, int | float)
        ):
            raise TypeError("The worker timeout is a number of seconds.")
        if timeout is not None and timeout < 0:
            raise ValueError("The worker timeout is zero or positive.")
        job_id = str(uuid.uuid4())
        process = subprocess.Popen(
            worker_command(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        assert process.stdin is not None
        assert process.stdout is not None
        assert process.stderr is not None
        stderr_text: list[str] = []

        def _read_stderr() -> None:
            stderr_text.append(process.stderr.read() if process.stderr else "")

        stderr_thread = threading.Thread(target=_read_stderr, daemon=True)
        stderr_thread.start()
        lines: Queue[str | None] = Queue()

        def _read_stdout() -> None:
            assert process.stdout is not None
            for line in process.stdout:
                lines.put(line)
            lines.put(None)

        threading.Thread(target=_read_stdout, daemon=True).start()
        process.stdin.write(
            dumps(
                {
                    "id": job_id,
                    "job": "export",
                    "params": dict(params),
                    "v": PROTOCOL_VERSION,
                }
            )
            + "\n"
        )
        process.stdin.flush()
        terminal: dict[str, Any] | None = None
        saw_exit = False
        killed = False
        deadline = None if timeout is None else time.monotonic() + timeout
        while terminal is None and not killed:
            if deadline is not None and time.monotonic() >= deadline:
                if process.poll() is None:
                    process.kill()
                killed = True
                break
            try:
                line = lines.get(timeout=0.05)
            except Empty:
                if process.poll() is not None:
                    if saw_exit:
                        break
                    saw_exit = True
                continue
            if line is None:
                break
            try:
                message = loads(line)
            except ProtocolError as exc:
                process.kill()
                _finish(process)
                raise ProtocolError(str(exc)) from exc
            if message.get("event") in {"result", "failure", "cancelled"}:
                terminal = message
        if process.poll() is None:
            process.stdin.close()
            try:
                process.wait(timeout=max(self.grace_period, 2.0))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2.0)
        stderr_thread.join(timeout=2.0)
        stderr = "".join(stderr_text)
        if not stderr_is_ids_and_hashes(stderr):
            raise ProtocolError(
                "stderr carries a job id and an optional sha256 digest."
            )
        if terminal is None or killed:
            return ExportJob(event="failure", reason=WORKER_TERMINATED)
        return export_result_from_message(terminal, stderr)


def _write_cancel(process: subprocess.Popen[str], job_id: str) -> None:
    if process.stdin is None or process.poll() is not None:
        return
    process.stdin.write(dumps({"cancel": job_id}) + "\n")
    process.stdin.flush()


def _finish(process: subprocess.Popen[str]) -> None:
    if process.poll() is None:
        process.kill()
    try:
        process.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        return


def result_from_message(message: Mapping[str, Any], stderr: str = "") -> WorkerResult:
    event = message.get("event")
    if event == "result":
        records = decode_records(message.get("records"))
        view = message.get("view")
        if not isinstance(view, dict):
            raise ProtocolError("A rank result has a view.")
        session = rebuild_session(records, view)
        return WorkerResult(
            event="result",
            session=session,
            run=session.algorithm_run(),
            records=records,
            stderr=stderr,
        )
    if event == "cancelled":
        records = decode_records(message.get("records"))
        stage = message.get("stage")
        if not isinstance(stage, str):
            raise ProtocolError("A cancelled rank names its stage.")
        runs = [item for item in records if isinstance(item, AlgorithmRun)]
        cancelled = next((item for item in runs if item.status == "cancelled"), None)
        if cancelled is None:
            raise ProtocolError("A cancelled rank includes its cancelled run.")
        return WorkerResult(
            event="cancelled",
            run=cancelled,
            records=records,
            stage=stage,
            stderr=stderr,
        )
    if event == "failure":
        reason = message.get("reason")
        if not isinstance(reason, str):
            raise ProtocolError("A failure names its reason.")
        failure = _failure_from_reason(reason)
        return WorkerResult(
            event="failure",
            failure=failure,
            reason=reason,
            stderr=stderr,
        )
    raise ProtocolError(
        "A worker event is started, progress, result, failure, or cancelled."
    )


def assemble_result_from_message(
    message: Mapping[str, Any], stderr: str = ""
) -> AssembleJob:
    """Read one assemble protocol message. ``stderr`` is checked by the caller."""
    del stderr
    if message.get("job") != "assemble":
        raise ProtocolError("An assemble result names its job.")
    event = message.get("event")
    if event == "result":
        view = message.get("view")
        if not isinstance(view, dict):
            raise ProtocolError("An assemble result has a view.")
        try:
            return assemble_job_from_view(decode_records(message.get("records")), view)
        except (OSError, ValueError, RecursionError) as exc:
            raise ProtocolError(str(exc)) from exc
    if event == "cancelled":
        stage = message.get("stage")
        if not isinstance(stage, str):
            raise ProtocolError("A cancelled assemble names its stage.")
        return AssembleJob(event="cancelled", stage=stage, reason="cancelled")
    if event == "failure":
        reason = message.get("reason")
        if not isinstance(reason, str):
            raise ProtocolError("A failure names its reason.")
        return AssembleJob(event="failure", reason=reason)
    raise ProtocolError(
        "A worker event is started, progress, result, failure, or cancelled."
    )


def export_result_from_message(
    message: Mapping[str, Any], stderr: str = ""
) -> ExportJob:
    """Read one export protocol message. ``stderr`` is checked by the caller."""
    del stderr
    if message.get("job") != "export":
        raise ProtocolError("An export result names its job.")
    event = message.get("event")
    if event == "result":
        view = message.get("view")
        if not isinstance(view, dict):
            raise ProtocolError("An export result has a view.")
        try:
            return export_job_from_view(view)
        except (OSError, ValueError, RecursionError) as exc:
            raise ProtocolError(str(exc)) from exc
    if event == "cancelled":
        stage = message.get("stage")
        if not isinstance(stage, str):
            raise ProtocolError("A cancelled export names its stage.")
        return ExportJob(event="cancelled", stage=stage, reason="cancelled")
    if event == "failure":
        reason = message.get("reason")
        if not isinstance(reason, str):
            raise ProtocolError("A failure names its reason.")
        return ExportJob(event="failure", reason=reason)
    raise ProtocolError(
        "A worker event is started, progress, result, failure, or cancelled."
    )


def recognize_result_from_message(
    message: Mapping[str, Any], stderr: str = ""
) -> RecognizeJob:
    """Read one recognize protocol message. ``stderr`` is checked by the caller."""
    del stderr
    if message.get("job") != "recognize":
        raise ProtocolError("A recognize result names its job.")
    event = message.get("event")
    if event == "result":
        view = message.get("view")
        if not isinstance(view, dict):
            raise ProtocolError("A recognize result has a view.")
        return RecognizeJob(
            event="result",
            records=decode_records(message.get("records")),
            view=view,
        )
    if event == "cancelled":
        stage = message.get("stage")
        if not isinstance(stage, str):
            raise ProtocolError("A cancelled recognize names its stage.")
        return RecognizeJob(
            event="cancelled",
            records=decode_records(message.get("records")),
            stage=stage,
        )
    if event == "failure":
        reason = message.get("reason")
        if not isinstance(reason, str):
            raise ProtocolError("A failure names its reason.")
        encoded = message.get("records")
        records = () if encoded is None else decode_records(encoded)
        return RecognizeJob(event="failure", records=records, reason=reason)
    raise ProtocolError(
        "A worker event is started, progress, result, failure, or cancelled."
    )


def _failure_from_reason(reason: str) -> ReviewFailure | None:
    record, separator, detail = reason.partition(": ")
    if separator == "" or record == "":
        return None
    return ReviewFailure(record, detail)
