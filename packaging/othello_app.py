"""The program the packaged app starts: Othello in its own window."""

import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from othello.desktop import main

    sys.exit(main())
