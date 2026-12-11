#!/usr/bin/env python3
"""libc_tool entry point.

The implementation lives in the ``libctool`` package; this script only wires
it to the command line so existing invocations (``python3 libc_tool.py ...``)
keep working unchanged.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from libctool.cli import main  # noqa: E402

if __name__ == "__main__":
    main()
