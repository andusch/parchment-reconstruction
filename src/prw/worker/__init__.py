"""Worker process for one expensive job at a time.

``python -m prw.worker`` speaks the JSON-lines protocol in
``prw.worker.protocol``. The process imports no PySide6. Rank, assemble,
recognize, and export are the jobs this package runs. The default
workbench launch does not start it.
"""
