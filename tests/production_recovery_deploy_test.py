#!/usr/bin/env python3
"""Prevent regressions that leave the production site unreadable or unmigrated."""
from pathlib import Path
import sys

workflow = Path(__file__).resolve().parents[1].joinpath(
    '.github/workflows/deploy-production-ssh.yml'
).read_text(encoding='utf-8')

required = (
    'install -m 0644 php/migrate.php release/php/migrate.php',
    'getfacl -cp /var/www/tipotop.ru | grep -qx "group:www-data:r-x"',
    'getfacl -cp /var/www/tipotop.ru/releases | grep -qx "group:www-data:r-x"',
    'getfacl -cp /var/www/tipotop.ru/releases | grep -qx "default:group:www-data:r-x"',
    'chgrp -R www-data "\\$release"',
    'find "\\$release" -type d -exec chmod 0750 {} +',
    'find "\\$release" -type f -exec chmod 0640 {} +',
    'ln -sfn /var/www/tipotop.ru/shared/php/config.local.php "\\$release/php/config.local.php"',
    'php "\\$release/php/migrate.php"',
)

migration = Path(__file__).resolve().parents[1].joinpath('php/migrate.php').read_text(encoding='utf-8')
for table in ('users', 'login_rate_limits'):
    if "'" + table + "'" not in migration or 'information_schema.tables' not in migration:
        print('FAIL: migration must verify the required MySQL tables.', file=sys.stderr)
        sys.exit(1)
missing = [value for value in required if value not in workflow]
if missing:
    print(
        'FAIL: production recovery deployment is missing: ' + ', '.join(missing),
        file=sys.stderr,
    )
    sys.exit(1)

print('PASS: deployment keeps releases readable and initializes account tables')
