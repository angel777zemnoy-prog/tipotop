#!/usr/bin/env python3
"""Ensure production deployment uses verified SSH and ships the account backend."""
from pathlib import Path
import sys

workflow = Path(__file__).resolve().parents[1].joinpath('.github/workflows/deploy-production-ssh.yml').read_text(encoding='utf-8')
forbidden = ('FTP_PASSWORD', 'ftp://', 'curl --fail')
found = [value for value in forbidden if value in workflow]
if found:
    print('FAIL: production deployment must not retain FTP transport: ' + ', '.join(found), file=sys.stderr)
    sys.exit(1)
required = (
    'TIPOTOP_SSH_HOST',
    'TIPOTOP_SSH_USER',
    'TIPOTOP_SSH_PRIVATE_KEY',
    'TIPOTOP_DEPLOY_PATH',
    'ssh-ed25519',
    'StrictHostKeyChecking=yes',
    'rsync -a --delete',
    '--chown=:www-data',
    'releases/${GITHUB_SHA}',
    'php/api.php',
    'php/bootstrap.php',
    'shared/php/config.local.php',
    'test "$DEPLOY_PATH" = \'/var/www/tipotop.ru\'',
    'id -nG | grep -Eq "(^| )www-data( |$)"',
    'test -f "\\$release/index.html"',
    'workflow_dispatch',
    'branches:',
    '- main',
)
missing = [value for value in required if value not in workflow]
if missing:
    print('FAIL: missing secure release deployment component: ' + ', '.join(missing), file=sys.stderr)
    sys.exit(1)
print('PASS: SSH deployment packages the PHP account API into a versioned release')
