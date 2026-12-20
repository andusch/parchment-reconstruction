"""QProcess adapter for the worker protocol.

The UI thread writes a job and reads lines. It does not call
``load_ranked_joins``. A cancel line is cooperative. If the process is
still alive after the grace period, ``kill`` records ``worker_terminated``.
Pixel bytes are not read here.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from prw.review import RankRequest
from prw.worker.jobs import (
    AssembleJob,
    ExportJob,
    RecognizeJob,
    params_from_request,
)
from prw.worker.protocol import (
    PROTOCOL_VERSION,
    WORKER_TERMINATED,
    ProtocolError,
    dumps,
    loads,
)
from prw.worker_client import (
    GRACE_PERIOD_S,
    WorkerResult,
    assemble_result_from_message,
    export_result_from_message,
    recognize_result_from_message,
    result_from_message,
    terminated_run,
    worker_command,
)


class WorkerBridge(QObject):
    """One child process. ``finished`` carries a ``WorkerResult``."""

    finished = Signal(object)
    progress = Signal(str)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        grace_period: float = GRACE_PERIOD_S,
    ) -> None:
        super().__init__(parent)
        self._grace_ms = int(grace_period * 1000)
        self._process = QProcess(self)
        self._process.setProgram(worker_command()[0])
        self._process.setArguments(worker_command()[1:])
        self._process.readyReadStandardOutput.connect(self._read_stdout)
        self._process.finished.connect(self._on_finished)
        self._process.errorOccurred.connect(self._on_error)
        self._buffer = ""
        self._request: RankRequest | None = None
        self._job = "rank"
        self._job_id = ""
        self._done = False
        self._stderr: list[str] = []
        self._process.readyReadStandardError.connect(self._read_stderr)
        self._kill_timer = QTimer(self)
        self._kill_timer.setSingleShot(True)
        self._kill_timer.timeout.connect(self._kill)

    def is_running(self) -> bool:
        """True while the child process has been started and has not exited."""
        return self._process.state() != QProcess.ProcessState.NotRunning

    def start(self, request: RankRequest) -> None:
        """Spawn the worker and send one rank job."""
        self._request = request
        self._job = "rank"
        self._begin("rank", params_from_request(request))

    def start_assemble(self, params: Mapping[str, Any]) -> None:
        """Spawn the worker and send one assemble job. Pixels are not included."""
        self._request = None
        self._job = "assemble"
        self._begin("assemble", dict(params))

    def start_recognize(self, params: Mapping[str, Any]) -> None:
        """Spawn the worker and send one recognize job. Pixels stay on disk."""
        self._request = None
        self._job = "recognize"
        self._begin("recognize", dict(params))

    def start_export(self, params: Mapping[str, Any]) -> None:
        """Spawn the worker and send one export job. Bundle bytes stay on disk."""
        self._request = None
        self._job = "export"
        self._begin("export", dict(params))

    def _begin(self, job: str, params: Mapping[str, Any]) -> None:
        if self.is_running():
            raise RuntimeError("A worker bridge runs one job at a time.")
        self._job_id = str(uuid.uuid4())
        self._done = False
        self._buffer = ""
        self._stderr = []
        self._process.start()
        payload = dumps(
            {
                "id": self._job_id,
                "job": job,
                "params": dict(params),
                "v": PROTOCOL_VERSION,
            }
        )
        self._process.write((payload + "\n").encode("utf-8"))

    def cancel(self) -> None:
        """Ask the child to stop, then kill it if the grace period expires."""
        if self._done or not self.is_running():
            return
        line = dumps({"cancel": self._job_id}) + "\n"
        self._process.write(line.encode("utf-8"))
        self._kill_timer.start(self._grace_ms)

    def shutdown(self) -> None:
        """Cancel, wait out the grace period, and kill a process that remains."""
        if not self.is_running():
            return
        self.cancel()
        if self._process.waitForFinished(self._grace_ms):
            return
        self._kill()
        self._process.waitForFinished(2000)

    def _read_stdout(self) -> None:
        chunk = _text(self._process.readAllStandardOutput().data())
        self._buffer += chunk
        while "\n" in self._buffer:
            line, _, rest = self._buffer.partition("\n")
            self._buffer = rest
            self._on_line(line)

    def _read_stderr(self) -> None:
        self._stderr.append(_text(self._process.readAllStandardError().data()))

    def _on_line(self, line: str) -> None:
        if self._done or line == "":
            return
        try:
            message = loads(line)
        except ProtocolError:
            self._complete(
                WorkerResult(
                    event="failure",
                    reason="malformed",
                    stderr="".join(self._stderr),
                )
            )
            self._process.kill()
            return
        event = message.get("event")
        if event == "progress":
            stage = message.get("stage")
            if isinstance(stage, str):
                self.progress.emit(stage)
            return
        if event not in {"result", "failure", "cancelled"}:
            return
        self._complete(self._result(message))

    def _on_error(self, error: QProcess.ProcessError) -> None:
        if self._done or error == QProcess.ProcessError.UnknownError:
            return
        if self._process.state() != QProcess.ProcessState.NotRunning:
            return
        request = self._request
        if request is None:
            self._complete(WorkerResult(event="failure", reason=WORKER_TERMINATED))
            return
        self._complete(
            WorkerResult(
                event="failure",
                run=terminated_run(request),
                reason=WORKER_TERMINATED,
            )
        )

    def _on_finished(self) -> None:
        if self._done:
            return
        request = self._request
        if request is None:
            self._complete(WorkerResult(event="failure", reason=WORKER_TERMINATED))
            return
        self._complete(
            WorkerResult(
                event="failure",
                run=terminated_run(request),
                reason=WORKER_TERMINATED,
                stderr="".join(self._stderr),
            )
        )

    def _kill(self) -> None:
        if self._done or not self.is_running():
            return
        self._process.kill()

    def _result(
        self, message: dict[str, Any]
    ) -> WorkerResult | AssembleJob | RecognizeJob | ExportJob:
        try:
            if self._job == "assemble":
                return assemble_result_from_message(message, "".join(self._stderr))
            if self._job == "recognize":
                return recognize_result_from_message(message, "".join(self._stderr))
            if self._job == "export":
                return export_result_from_message(message, "".join(self._stderr))
            return result_from_message(message, "".join(self._stderr))
        except ProtocolError as exc:
            return WorkerResult(event="failure", reason=str(exc))

    def _complete(
        self, result: WorkerResult | AssembleJob | RecognizeJob | ExportJob
    ) -> None:
        if self._done:
            return
        self._done = True
        self._kill_timer.stop()
        if self.is_running():
            self._process.closeWriteChannel()
        self.finished.emit(result)


def _text(payload: bytes | bytearray | memoryview) -> str:
    if isinstance(payload, bytes):
        return payload.decode("utf-8")
    return bytes(payload).decode("utf-8")
