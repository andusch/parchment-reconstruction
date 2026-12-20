"""Readers see one current phase, and ADR decision status stays put."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PHASE = "- Phase: P6 is Done. P0 through P5 are Done. P7 is Done. P8 is Done."

ACTIVE = (
    "README.md",
    "AGENTS.md",
    "docs/PRD.md",
    "docs/ROADMAP.md",
    "docs/ARCHITECTURE.md",
    "docs/DATA_MODEL.md",
    "docs/ALGORITHM.md",
    "docs/EVALUATION.md",
    "docs/OPEN_QUESTIONS.md",
    "docs/RISK_REGISTER.md",
    "docs/SCAN_PROTOCOL.md",
    "docs/SECURITY_AND_PRIVACY.md",
    "docs/UI_STYLE_GUIDE.md",
    "docs/USAGE.md",
    ".cursor/skills/verify-prw/SKILL.md",
    ".cursor/skills/verify-prw/features/README.md",
)

NOTES = (
    "docs/adr/README.md",
    "docs/pilot-cma-1999-137.md",
    "docs/pilot-first-run.md",
    "docs/pilot-import-path.md",
    "docs/pilot-multi-fragment-pool.md",
    "docs/pilot-public-corpus.md",
    "docs/ragged-synthetic-demo.md",
    "docs/reviewed_resolutions/R0-01.md",
    "samples/fragmented-leaf/README.md",
    "samples/ragged-leaf/README.md",
)

STALE = (
    "Draft for review",
    "Phase: P0",
    "no module code",
    "P0 has no application",
    "P0 runs no benchmark",
    "does not implement stages",
    "logical structure only",
    "later ingest will check",
    "P0 mitigations are documentary",
    "P0 describes the structure",
    "P7 and P8 stay later",
    "does not meet its exit criteria",
    "P7's exit criteria are not met",
    "P6 is not Done",
    "P6 is not complete",
    "P6 stays in progress",
    "P8 is not started",
    "This checkout still writes no export",
    "Scholarly export is not in this tree",
    "P0 does not generate them",
    "P0 adds no dependencies",
    "headless path through assembly reports",
    "This checkout does not depend on Kraken",
)

PROPOSED = {
    "docs/adr/0008-rigid-rectangular-page.md",
}


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _status_line(rel: str) -> str:
    for line in _text(rel).splitlines():
        if line.startswith("- Status:"):
            return line
    raise AssertionError(rel)


def test_living_documents_state_the_current_phase() -> None:
    feature_dir = ROOT / ".cursor/skills/verify-prw/features"
    feature_docs = tuple(
        str(path.relative_to(ROOT)) for path in sorted(feature_dir.glob("*.md"))
    )
    for rel in ACTIVE + feature_docs:
        text = _text(rel)
        status = _status_line(rel)
        assert status.startswith("- Status: Active"), rel
        assert PHASE in text, rel
        for stale in STALE:
            assert stale not in text, (rel, stale)


def test_notes_name_the_same_phase() -> None:
    for rel in NOTES:
        assert PHASE in _text(rel), rel


def test_phase_index_matches_the_tree() -> None:
    assert _status_line("tasks/P5.md") == "- Status: Done"
    assert _status_line("tasks/P6.md") == "- Status: Done"
    assert _status_line("tasks/P7.md") == "- Status: Done"
    assert _status_line("tasks/P8.md") == "- Status: Done"


def test_template_is_not_stuck_on_p0() -> None:
    text = _text("docs/templates/task-ticket.md")
    assert text.splitlines()[2] == "- Status: Template"
    assert "- Phase: P0" not in text
    assert "The current phase is P8 Done." in text


def test_adr_decision_status_stays_put() -> None:
    index = _text("docs/adr/README.md")
    assert "| Project persistence | Accepted |" in index
    assert "| Rigid rectangular page | Proposed |" in index
    for path in sorted((ROOT / "docs/adr").glob("0*.md")):
        rel = path.relative_to(ROOT).as_posix()
        status = _status_line(rel)
        if rel in PROPOSED:
            assert status == "- Status: Proposed", rel
        else:
            assert status == "- Status: Accepted", rel
    for rel in (
        "docs/adr/0021-export-omits-actor-strings.md",
        "docs/adr/0022-free-text-restriction-note.md",
        "docs/adr/0023-unlabeled-gap-markers.md",
        "docs/adr/0024-restoration-authoring-out-of-p8-v1.md",
    ):
        assert _status_line(rel) == "- Status: Accepted", rel
    assert "| Export omits actor strings by default | Accepted |" in index
    assert "| Free-text restriction note on export | Accepted |" in index
    assert "| Export emits unlabeled gap markers | Accepted |" in index
    assert "| Scholarly restoration authoring is out of P8 v1 | Accepted |" in index


def test_risk_residuals_do_not_wait_on_finished_phases() -> None:
    text = _text("docs/RISK_REGISTER.md")
    assert "Open until P1" not in text
    assert "Open until P7" not in text
    assert "benchmark harness exists" not in text
    assert "P7's official exit criteria are met." in text
    assert "Open until P8" not in text
    assert "P8's official exit criteria are met." in text


def test_p7_exit_is_recorded() -> None:
    for rel in ("docs/ROADMAP.md", "docs/USAGE.md", "tasks/P7.md"):
        text = _text(rel)
        assert "P7's official exit criteria are met." in text, rel
        assert "P7's exit criteria are not met" not in text, rel
    assert "P8 is Done." in _text("docs/ROADMAP.md")
    assert "P6 is not Done." in _text("tasks/P7.md")


def test_p6_exit_is_recorded() -> None:
    for rel in ("docs/ROADMAP.md", "tasks/P6.md"):
        text = _text(rel)
        assert "P6's official exit criteria are met." in text, rel
        assert "P6 is not Done." not in text, rel
    assert "P6 is Done." in _text("docs/USAGE.md")
    assert "P8 is not started." in _text("tasks/P6.md")


def test_p8_exit_is_recorded() -> None:
    for rel in ("docs/ROADMAP.md", "docs/USAGE.md", "tasks/P8.md"):
        text = _text(rel)
        assert "P8's official exit criteria are met." in text, rel
    assert "P8 is Done." in _text("AGENTS.md")
    assert "Q-SCI-15" in _text("tasks/P8.md")
    assert "Every join is a hypothesis." in _text("tasks/P8.md")
    assert "Rank 1 is not a mate." in _text("tasks/P8.md")


def _has_long_hex(text: str, width: int) -> bool:
    run = 0
    for char in text.lower():
        if char in "0123456789abcdef":
            run += 1
            if run >= width:
                return True
        else:
            run = 0
    return False


def test_htr_weight_fetch_records_the_approval_without_a_pin() -> None:
    rel = "docs/adr/0019-htr-weight-fetch.md"
    text = _text(rel)
    assert _status_line(rel) == "- Status: Accepted"
    assert (
        _status_line("docs/adr/0001-local-only-processing.md") == "- Status: Accepted"
    )
    assert (
        _status_line("docs/adr/0010-local-greek-htr-runtime.md") == "- Status: Accepted"
    )
    assert "| HTR weight fetch | Accepted |" in _text("docs/adr/README.md")
    assert "ADR 0019" in _text("docs/adr/0001-local-only-processing.md")
    assert "ADR 0019" in _text("docs/adr/0010-local-greek-htr-runtime.md")
    assert "user-initiated HTTPS GET" in text
    assert "never runs in CI, and never runs in tests" in text
    assert "21788410" in text
    assert "e3411a453ce3b9e9efae3f8631d85762" in text
    assert "Kraken 7.1.1" in text
    assert "before any pin is committed" in text
    assert "This record does not contain that SHA-256." in text
    assert not _has_long_hex(text, 64)
    agents = _text("AGENTS.md")
    rule = "5. No network or cloud call without explicit implementation approval."
    assert rule in agents


def test_ragged_readme_names_the_script_pin() -> None:
    pin = "5b668f1ffdb78d4fbe5781c09a006038db29ecae"
    assert f"pinned={pin}" in _text("samples/ragged-leaf/run.sh")
    assert f"The default `--code-version` is `{pin}`" in _text(
        "samples/ragged-leaf/README.md"
    )
