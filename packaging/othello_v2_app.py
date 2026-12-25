"""The program the packaged Othello v2 app starts: the host and its window.

With `--stage <module>` the same program runs one stage's helper instead. The host starts each stage this way, in
its own process, because a packaged app has no Python to run `python -m v2.stage1.helper` with.
"""

import multiprocessing
import os
import sys

STAGES = ("v2.stage1.helper", "v2.stage2.helper", "v2.stage3.helper", "v2.headlines.worker")



def given(number: int, mode: str):
    """Windows only: the pipe this program was started with, when Python has not opened it itself."""
    try:
        import ctypes
        import msvcrt
        get = ctypes.windll.kernel32.GetStdHandle
        get.restype = ctypes.c_void_p
        handle = get(ctypes.c_ulong(number & 0xFFFFFFFF))
        if not handle or handle == ctypes.c_void_p(-1).value:
            return None
        return open(msvcrt.open_osfhandle(handle, os.O_RDONLY if mode == "r" else 0), mode, encoding="utf-8", errors="replace")
    except (ImportError, AttributeError, OSError, ValueError):
        return None


if __name__ == "__main__":
    multiprocessing.freeze_support()
    if len(sys.argv) > 1 and sys.argv[1] == "--stage":
        if len(sys.argv) < 3 or sys.argv[2] not in STAGES:
            sys.exit("Othello: unknown stage")
        # a windowed app may have no console, though Othello gave this copy pipes to read and write: use those, if any
        for name, number, mode in (("stdin", -10, "r"), ("stdout", -11, "w"), ("stderr", -12, "w")):
            if getattr(sys, name) is None:
                setattr(sys, name, given(number, mode) or open(os.devnull, mode, encoding="utf-8"))
        import importlib
        sys.exit(importlib.import_module(sys.argv[2]).main(sys.argv[3:]))
    from v2.host import main

    sys.exit(main())
