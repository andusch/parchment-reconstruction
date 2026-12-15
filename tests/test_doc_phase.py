"""Readers see one current phase, and ADR decision status stays put."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PHASE = (
    "- Phase: P6 is in progress. P0 through P5 are Done. "
    "P7 has a review window and a workbench window and does not meet "
    "its exit criteria. P8 is not started."
)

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
    "P0 does not generate them",
    "P0 adds no dependencies",
    "headless path through assembly reports",
    "This checkout does not depend on Kraken",
)

PROPOSED = {
    "docs/adr/0007-project-persistence.md",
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
    assert _status_line("tasks/P6.md") == "- Status: In progress"
    assert _status_line("tasks/P7.md") == "- Status: In progress"
    assert _status_line("tasks/P8.md") == "- Status: Stub"


def test_template_is_not_stuck_on_p0() -> None:
    text = _text("docs/templates/task-ticket.md")
    assert text.splitlines()[2] == "- Status: Template"
    assert "- Phase: P0" not in text
    assert "The current phase is P6 in progress." in text


def test_adr_decision_status_stays_put() -> None:
    index = _text("docs/adr/README.md")
    assert "| Project persistence | Proposed |" in index
    assert "| Rigid rectangular page | Proposed |" in index
    for path in sorted((ROOT / "docs/adr").glob("0*.md")):
        rel = str(path.relative_to(ROOT))
        status = _status_line(rel)
        if rel in PROPOSED:
            assert status == "- Status: Proposed", rel
        else:
            assert status == "- Status: Accepted", rel


def test_risk_residuals_do_not_wait_on_finished_phases() -> None:
    text = _text("docs/RISK_REGISTER.md")
    assert "Open until P1" not in text
    assert "benchmark harness exists" not in text


def test_ragged_readme_names_the_script_pin() -> None:
    pin = "5b668f1ffdb78d4fbe5781c09a006038db29ecae"
    assert f"pinned={pin}" in _text("samples/ragged-leaf/run.sh")
    assert f"The default `--code-version` is `{pin}`" in _text(
        "samples/ragged-leaf/README.md"
    )
