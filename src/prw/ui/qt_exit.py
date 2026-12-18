"""Hard exit that skips Qt's platform-plugin teardown.

POSIX ``os._exit`` skips C++ static destructors. Windows ``os._exit`` is
``ExitProcess``, which still runs ``DLL_PROCESS_DETACH``. The Windows CI
log shows the offscreen plugin then finishing a successful run with
``3221225477`` (``STATUS_ACCESS_VIOLATION``). ``TerminateProcess`` is the
Windows call that skips that detach, which is what ``os._exit`` already
does on POSIX.
"""

from __future__ import annotations

import os
import sys

_INSTALLED = False


def install_hard_exit() -> None:
    """On Windows, make ``os._exit`` skip Qt's DLL detach. Elsewhere, no-op."""
    global _INSTALLED
    if _INSTALLED or os.name != "nt":
        return
    current = os._exit

    def _exit(code: int = 0) -> None:
        sys.stdout.flush()
        sys.stderr.flush()
        import ctypes

        # The name is absent from the non-Windows ctypes stubs.
        windll_type = getattr(ctypes, "WinDLL", None)
        if windll_type is None:
            current(code)
            return
        kernel32 = windll_type("kernel32", use_last_error=True)
        kernel32.TerminateProcess(kernel32.GetCurrentProcess(), code & 0xFFFFFFFF)
        current(code)

    os._exit = _exit  # type: ignore[assignment]
    _INSTALLED = True
