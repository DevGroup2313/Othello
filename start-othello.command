#!/bin/bash
# macOS: double-click this file in Finder to start Othello in a Terminal window.
# Keep the window open while you use Othello; close it (or press Ctrl+C) to stop.
cd "$(dirname "$0")" || exit 1
exec ./start-othello.sh
