#!/usr/bin/env python3
"""Ensure test environment credentials cannot be overridden by config.local.php."""
from pathlib import Path
import sys

bootstrap = Path(__file__).resolve().parents[1].joinpath('php/bootstrap.php').read_text(encoding='utf-8')

environment_override = "foreach (array('dsn', 'user', 'password', 'environment') as $key)"
local_merge = "array_merge($config, $localValues)"

if environment_override not in bootstrap or local_merge not in bootstrap or bootstrap.index(environment_override) < bootstrap.index(local_merge):
    print('FAIL: environment configuration must override config.local.php for isolated tests.', file=sys.stderr)
    sys.exit(1)

print('PASS: environment configuration takes precedence over config.local.php')
