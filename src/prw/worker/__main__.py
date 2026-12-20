"""Run one worker process: ``python -m prw.worker``.

Stdin and stdout are the protocol. One job runs at a time. A cancel line
sets a flag the rank checks between stages. The process does not install a
signal handler. A parent that needs a hard stop kills the process itself.
"""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Mapping
from typing import Any

from prw.worker.jobs import (
    AssembleJob,
    ExportJob,
    RankJob,
    RecognizeJob,
    execute_assemble,
    execute_export,
    execute_rank,
    execute_recognize,
)
from prw.worker.protocol import (
    BOUNDARY_LISTEN_S,
    PROTOCOL_VERSION,
    ProtocolError,
    dumps,
    encode_records,
    loads,
    stderr_line,
)

_stdout_lock = threading.Lock()


def main() -> int:
    """Read protocol lines until stdin closes."""
    cancel_event = threading.Event()
    active_id: str | None = None
    job_thread: threading.Thread | None = None
    while True:
        line = sys.stdin.readline()
        if line == "":
            if job_thread is not None:
                job_thread.join()
            return 0
        try:
            message = loads(line)
        except ProtocolError:
            _emit({"event": "failure", "reason": "malformed", "v": PROTOCOL_VERSION})
            continue
        if "cancel" in message:
            cancel_id = message.get("cancel")
            if isinstance(cancel_id, str) and cancel_id == active_id:
                cancel_event.set()
            continue
        job_id = message.get("id")
        if not isinstance(job_id, str) or message.get("v") != PROTOCOL_VERSION:
            _emit({"event": "failure", "reason": "malformed", "v": PROTOCOL_VERSION})
            continue
        if job_thread is not None and job_thread.is_alive():
            _emit(
                {
                    "event": "failure",
                    "id": job_id,
                    "reason": "one job at a time",
                    "v": PROTOCOL_VERSION,
                }
            )
            continue
        params = message.get("params")
        job_name = message.get("job")
        if not isinstance(job_name, str) or not isinstance(params, dict):
            _emit(
                {
                    "event": "failure",
                    "id": job_id,
                    "reason": "malformed",
                    "v": PROTOCOL_VERSION,
                }
            )
            continue
        cancel_event.clear()
        active_id = job_id
        job_thread = threading.Thread(
            target=_execute,
            args=(job_id, job_name, params, cancel_event),
            daemon=True,
        )
        job_thread.start()


def _execute(
    job_id: str,
    job_name: str,
    params: Mapping[str, Any],
    cancel_event: threading.Event,
) -> None:
    _stderr(job_id)
    _emit({"event": "started", "id": job_id, "v": PROTOCOL_VERSION})
    if job_name not in {"rank", "assemble", "recognize", "export"}:
        _emit(
            {
                "event": "failure",
                "id": job_id,
                "reason": "unknown job",
                "v": PROTOCOL_VERSION,
            }
        )
        return

    def should_cancel() -> bool:
        return cancel_event.is_set()

    def on_stage(stage: str) -> None:
        _emit(
            {
                "event": "progress",
                "id": job_id,
                "stage": stage,
                "v": PROTOCOL_VERSION,
            }
        )
        _listen(cancel_event)

    assembled: AssembleJob | None = None
    ranked: RankJob | None = None
    recognized: RecognizeJob | None = None
    exported: ExportJob | None = None
    try:
        if job_name == "assemble":
            assembled = execute_assemble(
                params, should_cancel=should_cancel, on_stage=on_stage
            )
        elif job_name == "recognize":
            recognized = execute_recognize(
                params, should_cancel=should_cancel, on_stage=on_stage
            )
        elif job_name == "export":
            exported = execute_export(
                params, should_cancel=should_cancel, on_stage=on_stage
            )
        else:
            ranked = execute_rank(
                params, should_cancel=should_cancel, on_stage=on_stage
            )
    except (OSError, ValueError, RecursionError) as exc:
        _emit(
            {
                "event": "failure",
                "id": job_id,
                "reason": str(exc),
                "v": PROTOCOL_VERSION,
            }
        )
        return
    if assembled is not None:
        _emit_assemble(job_id, assembled)
        return
    if recognized is not None:
        _emit_recognize(job_id, recognized)
        return
    if exported is not None:
        _emit_export(job_id, exported)
        return
    if ranked is None:
        raise RuntimeError("A worker job did not finish.")
    _emit_outcome(job_id, ranked)


def _emit_assemble(job_id: str, outcome: AssembleJob) -> None:
    if outcome.run is not None:
        _stderr(job_id, outcome.run.provenance.parameter_hash)
    message: dict[str, Any] = {
        "event": outcome.event,
        "id": job_id,
        "job": "assemble",
        "v": PROTOCOL_VERSION,
    }
    if outcome.event == "result":
        message["records"] = encode_records(outcome.records)
        message["view"] = outcome.view
    elif outcome.event == "cancelled":
        message["stage"] = outcome.stage
    elif outcome.reason is not None:
        message["reason"] = outcome.reason
    _emit(message)


def _emit_recognize(job_id: str, outcome: RecognizeJob) -> None:
    if outcome.run is not None:
        _stderr(job_id, outcome.run.provenance.parameter_hash)
    message: dict[str, Any] = {
        "event": outcome.event,
        "id": job_id,
        "job": "recognize",
        "v": PROTOCOL_VERSION,
    }
    if outcome.event == "result":
        message["records"] = encode_records(outcome.records)
        message["view"] = outcome.view
    elif outcome.event == "cancelled":
        message["records"] = encode_records(outcome.records)
        message["stage"] = outcome.stage
    elif outcome.reason is not None:
        message["reason"] = outcome.reason
    _emit(message)


def _emit_export(job_id: str, outcome: ExportJob) -> None:
    message: dict[str, Any] = {
        "event": outcome.event,
        "id": job_id,
        "job": "export",
        "v": PROTOCOL_VERSION,
    }
    if outcome.event == "result":
        message["view"] = outcome.view
    elif outcome.event == "cancelled":
        message["stage"] = outcome.stage
    elif outcome.reason is not None:
        message["reason"] = outcome.reason
    _emit(message)


def _emit_outcome(job_id: str, outcome: RankJob) -> None:
    if outcome.run is not None:
        _stderr(job_id, outcome.run.provenance.parameter_hash)
    message: dict[str, Any] = {
        "event": outcome.event,
        "id": job_id,
        "v": PROTOCOL_VERSION,
    }
    if outcome.event == "result":
        message["records"] = encode_records(outcome.records)
        message["view"] = outcome.view
    elif outcome.event == "cancelled":
        message["records"] = encode_records(outcome.records)
        message["stage"] = outcome.stage
    elif outcome.reason is not None:
        message["reason"] = outcome.reason
    _emit(message)


def _listen(cancel_event: threading.Event) -> None:
    """Give a cancel line written in response to progress time to arrive."""
    deadline = time.monotonic() + BOUNDARY_LISTEN_S
    while time.monotonic() < deadline:
        if cancel_event.is_set():
            return
        time.sleep(0.005)


def _emit(message: Mapping[str, Any]) -> None:
    line = dumps(message)
    with _stdout_lock:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def _stderr(job_id: str, digest: str | None = None) -> None:
    sys.stderr.write(stderr_line(job_id, digest) + "\n")
    sys.stderr.flush()


if __name__ == "__main__":
    raise SystemExit(main())
