"""User-visible wording: hypotheses stay hypotheses.

The design's standing sentence is "Every join is a hypothesis. Rank 1 is
not a mate." It is required in each module listed in ``REQUIRED_PHRASES``.
Today that is the workbench status reminder. Later UI and export modules
append their own entry here, for example:

- ``prw.assembly_view``, shown by the assemblies dock:
  "Assembly hypothesis. Rank 1 is not the page."
- ``prw.readings_view``, shown by the readings dock:
  "Machine reading, interpretation, not validated. "
  "No accuracy claim on real manuscripts."
- a named reconstruction label, which must start
  "Working reconstruction (hypothesis):" and must not say
  "the reconstruction".

``SCANNED_MODULES`` is the set checked against ``DENIED_PHRASES``. A later
ticket extends that tuple when it adds a module that shows or prints text.
The review window keeps its existing banner ("not a historical join and it
is not the answer"); this test does not rewrite it.

Denied phrases come from the design (never "the reconstruction"), the
forbidden field names in ``docs/DATA_MODEL.md`` (``correct_join``,
``original_text``), ``docs/UI_STYLE_GUIDE.md`` (never a truth label),
``docs/RISK_REGISTER.md`` R-01, and the evidence rule against claiming the
true join. A failure names the file and the phrase.
"""

import ast
import re
from pathlib import Path

import pytest

_SRC = Path(__file__).resolve().parents[1] / "src"

# Modules whose non-docstring string literals a person can see: Qt labels,
# banners, CLI help, and text the CLI prints. Append a module when a later
# change adds user-visible copy outside this list.
SCANNED_MODULES: tuple[str, ...] = (
    "prw.assemblies",
    "prw.assembly_view",
    "prw.assembly_join_presence",
    "prw.character_error",
    "prw.language_quality",
    "prw.declared_sum_comparison",
    "prw.drawn_lines",
    "prw.cli",
    "prw.export",
    "prw.join_recall",
    "prw.outline_agreement",
    "prw.placement_error",
    "prw.reading_log",
    "prw.readings_view",
    "prw.recognize",
    "prw.review",
    "prw.review_qt",
    "prw.review_window",
    "prw.reconstruction_log",
    "prw.reconstructions",
    "prw.validation",
    "prw.ui.components",
    "prw.ui.docks.assemblies",
    "prw.ui.docks.readings",
    "prw.ui.docks.reconstructions",
    "prw.ui.export_dialog",
    "prw.worker.jobs",
    "prw.ui.showcase",
    "prw.workbench",
    "prw.workbench_qt",
    "prw.workbench_window",
)

STANDING_HYPOTHESIS = "Every join is a hypothesis. Rank 1 is not a mate."

# module name -> phrases that module's user-visible strings must contain.
REQUIRED_PHRASES: dict[str, tuple[str, ...]] = {
    "prw.assembly_view": ("Assembly hypothesis. Rank 1 is not the page.",),
    "prw.drawn_lines": (
        "Hand-drawn line, interpretation, producer human, fragment_local_mm.",
        "No model in cache. Download PP-OCRv6 medium, 63.8 MB, Apache-2.0, "
        "from zenodo.org. Only a file request is made; no project data leaves "
        "the machine.",
    ),
    "prw.readings_view": (
        "Machine reading, interpretation, not validated. "
        "No accuracy claim on real manuscripts.",
        "unranked: no `htr` score",
    ),
    "prw.reconstructions": ("Working reconstruction (hypothesis):",),
    "prw.ui.docks.reconstructions": (
        "A working reconstruction is a hypothesis. It does not replace the "
        "ranked joins. Rank 1 is not a mate.",
    ),
    "prw.export": (STANDING_HYPOTHESIS,),
    "prw.ui.export_dialog": (STANDING_HYPOTHESIS,),
    "prw.validation": (STANDING_HYPOTHESIS,),
    "prw.workbench_qt": (STANDING_HYPOTHESIS,),
}

# Case-folded phrases. Matched on whitespace-collapsed text with a boundary
# so "incorrect join" is not "correct join" and "is not a mate" is not
# "is a mate".
DENIED_PHRASES: tuple[str, ...] = (
    "the reconstruction",
    "correct join",
    "correct_join",
    "original text",
    "original_text",
    "the true join",
    "truth label",
    "is a mate",
)


def module_path(module: str) -> Path:
    return _SRC.joinpath(*module.split(".")).with_suffix(".py")


def _docstring_nodes(tree: ast.AST) -> set[int]:
    nodes: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(
            node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
        ):
            continue
        if not node.body:
            continue
        first = node.body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            nodes.add(id(first.value))
    return nodes


def user_visible_strings(path: Path) -> list[tuple[int, str]]:
    """Non-docstring string literals in ``path``, with their line numbers."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    docstrings = _docstring_nodes(tree)
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
        ):
            found.append((node.lineno, node.value))
    return found


def _folded(text: str) -> str:
    return " ".join(text.casefold().split())


def _denied_in(text: str) -> list[str]:
    folded = _folded(text)
    hits: list[str] = []
    for phrase in DENIED_PHRASES:
        pattern = r"(?<![a-z0-9_])" + re.escape(phrase) + r"(?![a-z0-9_])"
        if re.search(pattern, folded):
            hits.append(phrase)
    return hits


def test_scanned_modules_and_required_phrases_name_real_files() -> None:
    missing = [
        module for module in SCANNED_MODULES if not module_path(module).is_file()
    ]
    assert missing == []
    outside = sorted(set(REQUIRED_PHRASES) - set(SCANNED_MODULES))
    assert outside == []


def test_standing_hypothesis_wording_is_present() -> None:
    failures: list[str] = []
    for module, phrases in REQUIRED_PHRASES.items():
        path = module_path(module)
        visible = "\n".join(text for _, text in user_visible_strings(path))
        normalized = " ".join(visible.split())
        for phrase in phrases:
            if phrase not in normalized:
                failures.append(f"{path}: missing required wording {phrase!r}")
    assert failures == []


def test_user_visible_strings_do_not_overclaim() -> None:
    failures: list[str] = []
    for module in SCANNED_MODULES:
        path = module_path(module)
        for line, text in user_visible_strings(path):
            for phrase in _denied_in(text):
                failures.append(f"{path}:{line}: denied phrase {phrase!r} in {text!r}")
    assert failures == []


@pytest.mark.parametrize("phrase", DENIED_PHRASES)
def test_denied_phrase_detector_flags_its_own_list(phrase: str) -> None:
    assert _denied_in(f"Shown to the user: {phrase}.") == [phrase]


def test_the_standing_sentence_is_not_itself_denied() -> None:
    assert _denied_in(STANDING_HYPOTHESIS) == []
    assert _denied_in("Rank 1 is not a mate.") == []


def test_naming_a_banned_claim_in_order_to_deny_it_still_matches() -> None:
    # The scan is a phrase ban, not a negation parser. User-visible copy
    # must not contain the phrase at all, including inside "not the ...".
    assert _denied_in("This is not the reconstruction of the page.") == [
        "the reconstruction"
    ]
