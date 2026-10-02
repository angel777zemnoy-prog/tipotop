#!/usr/bin/env python3
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
server = subprocess.Popen(['php', '-S', '127.0.0.1:18732', '-t', str(root)], cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
try:
    status = None
    for _ in range(20):
        try:
            urllib.request.urlopen('http://127.0.0.1:18732/php/migrate.php', timeout=1)
            status = 200
            break
        except urllib.error.HTTPError as error:
            status = error.code
            break
        except urllib.error.URLError:
            time.sleep(0.1)
    if status is None:
        print('FAIL: local PHP test server did not start.', file=sys.stderr)
        sys.exit(1)
    if status != 403:
        print('FAIL: migration must reject web requests, got HTTP {}'.format(status), file=sys.stderr)
        sys.exit(1)
    print('PASS: migration is CLI-only')
finally:
    server.terminate()
    server.wait(timeout=3)
