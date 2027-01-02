"""
main-srv/tests/conftest.py

Pytest bootstrap: adds main-srv/src to sys.path so that project modules
(memory.semantic_memory.*, services.*, etc.) are importable in unit tests.
"""

import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
