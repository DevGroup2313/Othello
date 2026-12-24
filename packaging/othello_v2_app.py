"""The program the packaged Othello v2 app starts: the host and its window.

With `--stage <module>` the same program runs one stage's helper instead. The host starts each stage this way, in
its own process, because a packaged app has no Python to run `python -m v2.stage1.helper` with.
"""

import multiprocessing
import os
import sys

STAGES = ("v2.stage1.helper", "v2.stage2.helper", "v2.stage3.helper")

if __name__ == "__main__":
    multiprocessing.freeze_support()
    if len(sys.argv) > 1 and sys.argv[1] == "--stage":
        if len(sys.argv) < 3 or sys.argv[2] not in STAGES:
            sys.exit("Othello: unknown stage")
        for name in ("stdout", "stderr"):          # a windowed app may have no console to write to
            if getattr(sys, name) is None:
                setattr(sys, name, open(os.devnull, "w"))
        import importlib
        sys.exit(importlib.import_module(sys.argv[2]).main(sys.argv[3:]))
    from v2.host import main

    sys.exit(main())
