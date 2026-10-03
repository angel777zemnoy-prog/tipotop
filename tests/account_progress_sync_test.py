#!/usr/bin/env python3
"""Require account-bound progress storage in MySQL and browser synchronisation."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
api = ROOT.joinpath('php/api.php').read_text(encoding='utf-8')
migration = ROOT.joinpath('php/migrate.php').read_text(encoding='utf-8')
html = ROOT.joinpath('index.html').read_text(encoding='utf-8')

checks = {
    'migration creates account progress table': 'CREATE TABLE IF NOT EXISTS user_progress' in migration,
    'migration links progress to the account UUID': 'user_uuid CHAR(36)' in migration,
    'API loads account progress': "action === 'progress_load'" in api,
    'API saves account progress': "action === 'progress_save'" in api,
    'API stores progress by authenticated UUID': '$_SESSION[\'user_uuid\']' in api and 'INSERT INTO user_progress' in api,
    'browser loads progress from the API': "progress_load: 'php/api.php?action=progress_load'" in html,
    'browser saves progress through the API': "progress_save: 'php/api.php?action=progress_save'" in html,
    'API protects cookie-authenticated writes from cross-site requests': 'function enforce_same_origin()' in api and 'enforce_same_origin();' in api,
    'API accepts empty progress maps': '$value !== array()' in api,
    'migration tracks progress generation': 'generation BIGINT UNSIGNED NOT NULL DEFAULT 0' in migration,
    'API serializes first writes with account row lock': 'SELECT uuid FROM users WHERE uuid = :uuid FOR UPDATE' in api,
    'API has account-wide reset action': "action === 'progress_reset'" in api,
    'browser retains cross-tab pending writes until covered': 'function removeCoveredPendingProgress(snapshot, generation)' in html,
    'browser gives each tab a distinct pending progress record': "function progressTabId()" in html,
}

failed = [label for label, passed in checks.items() if not passed]
if failed:
    print('FAIL: ' + '; '.join(failed), file=sys.stderr)
    sys.exit(1)

print('PASS: account progress synchronisation is wired to MySQL')
