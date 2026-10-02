#!/usr/bin/env python3
from pathlib import Path
import sys

html = Path(__file__).resolve().parents[1].joinpath('index.html').read_text(encoding='utf-8')
required = ('id="account-gate"', 'id="account-login"', 'id="account-password"', "api.php?action=register", "api.php?action=login")
missing = [value for value in required if value not in html]
if missing:
    print('FAIL: missing account UI/API wiring: ' + ', '.join(missing), file=sys.stderr)
    sys.exit(1)
print('PASS: account UI and API wiring present')
