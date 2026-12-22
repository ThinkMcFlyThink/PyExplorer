#!/usr/bin/env python3
"""
PyExplorer - entry point.

Run with:
    python main.py              # opens your last session (or your home folder)
    python main.py /some/path   # opens an extra tab at that path

Everything interesting lives in the ``explorer`` package. This file only
starts the application.
"""
import sys


def main() -> int:
    from explorer.app import run
    return run(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
