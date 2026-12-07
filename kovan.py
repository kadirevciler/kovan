#!/usr/bin/env python3
"""Kovan CLI girişi: python3 kovan.py <komut>"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kovan.cli import ana  # noqa: E402

if __name__ == "__main__":
    sys.exit(ana())
