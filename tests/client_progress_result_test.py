#!/usr/bin/env python3
"""Require client code to persist a completed level's best typing speed."""
from pathlib import Path
import sys

html = Path(__file__).resolve().parents[1].joinpath('index.html').read_text(encoding='utf-8')
required = "progress.best[lvlId] = Math.max(progress.best[lvlId]||0, speed);"

if required not in html:
    print('FAIL: finishLevel must save the best result before synchronising progress.', file=sys.stderr)
    sys.exit(1)

print('PASS: completed-level best result is persisted before sync')
