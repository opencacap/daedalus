#!/usr/bin/env python3
"""Run one daedalus-land review round on a pull request or merge request.

Usage: land.py --target <ref> --state-file <path> --dry-run <dir> [--full] [--budget <usd>] [--path workflow|skill]
"""
import sys

from daedalus_land.cli import main

if __name__ == "__main__":
    sys.exit(main())
