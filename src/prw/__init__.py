"""Parchment reconstruction workbench.

Headless use cases live in ``prw.ingest``, ``prw.frames``, ``prw.outlines``,
``prw.provenance``, ``prw.joins``, ``prw.assemblies``, ``prw.screening``,
``prw.edge_chord``, ``prw.pairwise_join``, ``prw.join_rank``,
``prw.assembly_run``, ``prw.assembly_rank``, ``prw.assembly_search``,
``prw.synthetic_tear``,
``prw.fixture_tiff``, ``prw.lossless_tiff``,
``prw.segment``, ``prw.scale``, ``prw.outline_agreement``,
``prw.join_recall``, ``prw.placement_error``,
``prw.assembly_join_presence``, ``prw.recognize``, ``prw.synthetic_line``,
``prw.character_error``, ``prw.language``, ``prw.review``, ``prw.codec``,
``prw.store``, ``prw.rank_project``, ``prw.validation``, ``prw.export``,
``prw.model_cache``, and ``prw.worker``. ``prw model fetch`` is the one
user-initiated weight GET. ``prw model status`` does not fetch. The
recognizer still does not download weights.
``python -m prw.worker`` runs one rank job off the UI thread. The default
workbench executor stays the Qt thread.
``prw.codec`` encodes and decodes the in-memory evidence records as canonical
JSON. It does not write a project directory. ``prw.store`` writes one when
a caller asks: ``manifest.json``, content-addressed ``originals/``, and
SQLite records. The project format is ADR-0007 option 3. A caller that
does not open a project keeps every current path in memory. ``prw rank
--project`` writes that rank and its validation decisions into an existing
project. ``prw decide`` appends one decision on a hypothesis that project
already stores. Accepting an assembly is blocked when a contained join is
rejected. Rejecting a join appends ``contested`` on each assembly that
contains it. A decision does not re-type the hypothesis. ``prw readings
add`` appends a human reading in that project. Accepting it does not
change the reading's class or a grapheme's text status. ``prw readings
list`` prints those readings. It does not rank them.
``python -m prw.cli`` calls ingest, frames, provenance, the synthetic fixture
generator, segmentation, caller-supplied scale, outline agreement, chord
edges, pairwise joins, join recall, assembly search, assembly rank,
placement error, end-to-end join presence, line recognition, character
error, and language scoring. It does not import Qt. Line recognition imports
Kraken only when ``recognize``, ``recognize-lines``, or ``character-error
--model`` runs, and only when the optional ``htr`` group is installed.
``recognize-lines`` crops supplied lines and does not detect them. Language
scoring does not import Kraken and does not download weights.
``prw-review`` opens the review window in ``prw.review_qt`` when
PySide6-Essentials is installed. That command is unfrozen.
``prw.fixture_tiff`` reads that writer's uncompressed grayscale layout.
``prw.lossless_tiff`` reads other classic lossless TIFF masters. Command
names are unfrozen and are not a stable interface. The project format is
ADR-0007 option 3, implemented by ``prw.store``.
"""

__version__ = "0.0.0"
