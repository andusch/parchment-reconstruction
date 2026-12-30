"""Import graph of the solvers, not a source-text ban.

``segment``, ``edge_chord``, ``pairwise_join``, ``join_rank``,
``assembly_rank``, ``assembly_search``, ``assembly_run``, ``scale``,
``language``, ``declared_weighted_sum``, and ``line_detect``
must not reach the benchmark generator, the recall writers, or
``prw.model_fetch``. ``recognize`` is under the same ban. The walk
follows import opcodes, including an import nested in a function and an
import that exists only in a helper those modules load. Renaming a string
in a solver file does not drop that edge. A fresh interpreter then imports
each solver and records every module the import system loads.
"""

import json
import subprocess
import sys
from modulefinder import ModuleFinder

_SOLVERS = (
    "prw.segment",
    "prw.sheet_split",
    "prw.edge_chord",
    "prw.edge_arc",
    "prw.pairwise_join",
    "prw.pairwise_join_v5",
    "prw.pairwise_join_v6",
    "prw.join_rank",
    "prw.assembly_rank",
    "prw.assembly_search",
    "prw.assembly_search_v5",
    "prw.assembly_project_pixel",
    "prw.assembly_run",
    "prw.scale",
    "prw.language",
    "prw.line_detect",
    "prw.declared_weighted_sum",
)
_BANNED = (
    "prw.synthetic_tear",
    "prw.synthetic_tear_v2",
    "prw.synthetic_line",
    "prw.synthetic_line_geometry",
    "prw.synthetic_language_quality",
    "prw.join_recall",
    "prw.false_join_rate",
    "prw.outline_agreement",
    "prw.placement_error",
    "prw.assembly_join_presence",
    "prw.assembly_coverage",
    "prw.character_error",
    "prw.line_detection_report",
    "prw.language_quality",
    "prw.declared_sum_comparison",
    "prw.model_fetch",
    "prw.pose_aware_metrics",
    "prw.benchmark_svg",
    "prw.benchmark_pairwise_v5",
)
_RECOGNIZE_BANNED = _BANNED
_RUNTIME_IMPORTS = """
import importlib
import json
import sys

banned = sys.argv[2:]
solver = sys.argv[1]


class _Trace:
    def __init__(self) -> None:
        self.seen: list[str] = []

    def find_spec(self, fullname: str, path: object, target: object = None) -> None:
        self.seen.append(fullname)
        return None


trace = _Trace()
sys.meta_path.insert(0, trace)
importlib.import_module(solver)
loaded = set(sys.modules) | set(trace.seen)
found = sorted(
    name
    for name in loaded
    if name in banned or any(name.startswith(item + ".") for item in banned)
)
print(json.dumps(found))
"""


def _banned(names: set[str]) -> list[str]:
    return sorted(
        name
        for name in names
        if name in _BANNED or any(name.startswith(f"{banned}.") for banned in _BANNED)
    )


class _Finder(ModuleFinder):
    """ModuleFinder that keeps walking when a namespace package has no loader.

    Python 3.12's ModuleFinder crashes on a namespace package such as
    ``setuptools._vendor``, which the optional ``htr`` extra installs.
    The banned modules are ordinary packages, so the walk still records them.
    """

    def import_hook(
        self,
        name: str,
        caller: object = None,
        fromlist: object = None,
        level: int = -1,
    ) -> object:
        try:
            return super().import_hook(name, caller, fromlist, level)
        except AttributeError:
            return None


def _import_graph(module_name: str) -> set[str]:
    finder = _Finder()
    finder.import_hook(module_name)
    if module_name not in finder.modules:
        raise AssertionError(f"{module_name} was not loaded by the import walk.")
    return set(finder.modules)


def test_solver_import_graph_excludes_the_generator_and_recall_writers() -> None:
    for module_name in _SOLVERS:
        banned = _banned(_import_graph(module_name))
        assert not banned, f"{module_name} import graph reaches {banned}"
        completed = subprocess.run(
            [sys.executable, "-c", _RUNTIME_IMPORTS, module_name, *_BANNED],
            capture_output=True,
            text=True,
            check=False,
        )
        assert completed.returncode == 0, completed.stderr
        loaded = json.loads(completed.stdout)
        assert loaded == [], f"{module_name} loaded {loaded}"


def test_recognize_does_not_import_the_benchmark_store() -> None:
    banned = _banned(_import_graph("prw.recognize"))
    assert not banned, f"prw.recognize import graph reaches {banned}"
    completed = subprocess.run(
        [sys.executable, "-c", _RUNTIME_IMPORTS, "prw.recognize", *_RECOGNIZE_BANNED],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    loaded = json.loads(completed.stdout)
    assert loaded == [], f"prw.recognize loaded {loaded}"
