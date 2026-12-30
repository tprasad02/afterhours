"""Run every test from the project's main folder: .venv/bin/python -m unittest"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "evals")]
