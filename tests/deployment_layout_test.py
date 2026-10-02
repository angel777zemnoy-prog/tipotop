#!/usr/bin/env python3
"""Ensure unencrypted FTP deployment never publishes the PHP account backend."""
from pathlib import Path
import sys

workflow = Path(__file__).resolve().parents[1].joinpath('.github/workflows/deploy-production-ftp.yml').read_text(encoding='utf-8')
forbidden = (
    "find php -type f -name '*.php'",
    "deploy/php",
    "${FTP_ROOT}/php/${encoded_filename}",
)
found = [value for value in forbidden if value in workflow]
if found:
    print('FAIL: unencrypted FTP deployment must not publish PHP API files: ' + ', '.join(found), file=sys.stderr)
    sys.exit(1)
if 'Block account UI until secure backend release' not in workflow:
    print('FAIL: FTP deployment must block an account UI until the PHP API has an approved release path.', file=sys.stderr)
    sys.exit(1)
if 'test -f php/api.php' not in workflow:
    print('FAIL: FTP deployment must fail closed when the account API source is present.', file=sys.stderr)
    sys.exit(1)
print('PASS: FTP deployment is limited to root HTML files')
