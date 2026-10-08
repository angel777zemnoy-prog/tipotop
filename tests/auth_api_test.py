#!/usr/bin/env python3
"""End-to-end checks for the PHP 8.3/MySQL account API."""
import http.cookiejar
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
PASSWORD_FILE = Path('/root/.hermes/tipotop-test/mysql-password')
PORT = 18731
BASE_URL = 'http://127.0.0.1:{}/php/api.php'.format(PORT)
DB_PORT = os.environ.get('TIPOTOP_TEST_DB_PORT', '3307')


def fail(message):
    raise AssertionError(message)


def request_json(opener, action, payload):
    body = json.dumps(payload).encode('utf-8')
    request = urllib.request.Request(
        BASE_URL + '?action=' + action,
        data=body,
        headers={
            'Content-Type': 'application/json',
            'Origin': 'http://127.0.0.1:{}'.format(PORT),
        },
        method='POST',
    )
    try:
        with opener.open(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode('utf-8'))
        except Exception:
            return exc.code, {}


def main():
    if not PASSWORD_FILE.is_file():
        fail('Temporary MySQL password file is absent.')

    environment = os.environ.copy()
    environment.update({
        'TIPOTOP_DB_DSN': 'mysql:host=127.0.0.1;port={};dbname=tipotop_auth_test;charset=utf8mb4'.format(DB_PORT),
        'TIPOTOP_DB_USER': 'tipotop_test',
        'TIPOTOP_DB_PASSWORD': PASSWORD_FILE.read_text().strip(),
        'TIPOTOP_APP_ENV': 'test',
    })

    migration = subprocess.run(
        ['php', 'php/migrate.php'], cwd=str(ROOT), env=environment,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    if migration.returncode != 0:
        fail('Migration must initialize the temporary database: ' + migration.stderr.strip())

    duplicate_check = subprocess.run(
        [
            'php', '-r',
            "require 'php/bootstrap.php'; $db = database(); $db->exec(\"DELETE FROM users WHERE login = 'raceuser'\"); "
            "$insert = $db->prepare('INSERT INTO users (uuid, login, password_hash, status) VALUES (?, ?, ?, ?)'); "
            "$insert->execute(array(uuid_v4(), 'raceuser', 'hash', 'active')); "
            "try { $insert->execute(array(uuid_v4(), 'raceuser', 'hash', 'active')); } "
            "catch (PDOException $error) { exit(is_duplicate_key_error($error) ? 0 : 1); } exit(1);",
        ],
        cwd=str(ROOT), env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    if duplicate_check.returncode != 0:
        fail('MySQL duplicate-key detection failed: ' + duplicate_check.stderr.strip())

    reset_environment = environment.copy()
    reset_environment['MYSQL_PWD'] = environment['TIPOTOP_DB_PASSWORD']
    reset = subprocess.run(
        [
            'mysql', '--protocol=tcp', '-h', '127.0.0.1', '-P', DB_PORT, '-u', 'tipotop_test',
            'tipotop_auth_test', '-e', 'SET FOREIGN_KEY_CHECKS = 0; TRUNCATE TABLE user_progress; TRUNCATE TABLE users; TRUNCATE TABLE login_rate_limits; SET FOREIGN_KEY_CHECKS = 1',
        ],
        env=reset_environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    if reset.returncode != 0:
        fail('Temporary MySQL database reset failed: ' + reset.stderr.strip())

    def record_from_distinct_ip(index):
        command = [
            'php', '-r',
            "$_SERVER['REMOTE_ADDR'] = '127.0.0.{}'; ".format(index + 1)
            + "require 'php/bootstrap.php'; echo record_failed_login(database(), 'concurrent-login');",
        ]
        return subprocess.run(
            command, cwd=str(ROOT), env=environment,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )

    with ThreadPoolExecutor(max_workers=8) as executor:
        rate_results = list(executor.map(record_from_distinct_ip, range(8)))
    if any(result.returncode != 0 for result in rate_results):
        fail('Concurrent MySQL rate-limit update failed.')
    attempt_counts = sorted(int(result.stdout.strip()) for result in rate_results)
    if attempt_counts != list(range(1, 9)):
        fail('Account-wide rate-limit updates must be atomic across IP addresses, got {}.'.format(attempt_counts))

    reset = subprocess.run(
        [
            'mysql', '--protocol=tcp', '-h', '127.0.0.1', '-P', DB_PORT, '-u', 'tipotop_test',
            'tipotop_auth_test', '-e', 'SET FOREIGN_KEY_CHECKS = 0; TRUNCATE TABLE user_progress; TRUNCATE TABLE users; TRUNCATE TABLE login_rate_limits; SET FOREIGN_KEY_CHECKS = 1',
        ],
        env=reset_environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    if reset.returncode != 0:
        fail('Temporary MySQL database reset after rate-limit test failed: ' + reset.stderr.strip())

    server = subprocess.Popen(
        ['php', '-S', '127.0.0.1:{} '.format(PORT).strip(), '-t', str(ROOT)],
        cwd=str(ROOT), env=environment,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        time.sleep(0.35)
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

        status, body = request_json(opener, 'register', {'login': 'player01', 'password': '123456'})
        if status != 201:
            fail('Registration must return HTTP 201, got {}: {}'.format(status, body))
        if body.get('login') != 'player01':
            fail('Registration must return the accepted login.')
        user_uuid = body.get('uuid', '')
        if len(user_uuid) != 36 or user_uuid[14] != '4':
            fail('Registration must return a UUID v4.')

        status, body = request_json(opener, 'register', {'login': 'player01', 'password': '123456'})
        if status != 409 or body.get('suggested_login') != 'player011':
            fail('Duplicate login must return HTTP 409 and the next unique suffix.')

        status, body = request_json(opener, 'register', {'login': 'player02', 'password': '12345a'})
        if status != 422:
            fail('Password other than exactly six digits must be rejected with HTTP 422.')

        status, body = request_json(opener, 'register', {'login': ' player03 ', 'password': '123456'})
        if status != 422:
            fail('Login with leading or trailing whitespace must be rejected with HTTP 422.')

        status, body = request_json(opener, 'login', {'login': 'player01', 'password': '123456'})
        if status != 200 or body.get('uuid') != user_uuid:
            fail('Correct login/password must authenticate the same UUID.')

        status, body = request_json(opener, 'me', {})
        if status != 200 or body.get('uuid') != user_uuid:
            fail('The authenticated session must return the same UUID.')

        saved_progress = {
            'unlocked': 3,
            'stars': {'1': 3, '2': 2},
            'best': {'1': 120, '2': 95},
            'ecoBadges': {'1': True},
        }
        status, body = request_json(opener, 'progress_save', {
            'progress': saved_progress,
            'revision': 0,
            'generation': 0,
        })
        if status != 200 or body.get('revision') != 1:
            fail('Saving completed-level progress must return revision 1, got {}: {}.'.format(status, body))

        second_device = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        status, body = request_json(second_device, 'login', {'login': 'player01', 'password': '123456'})
        if status != 200 or body.get('uuid') != user_uuid:
            fail('A second browser must authenticate the original account.')
        status, body = request_json(second_device, 'progress_load', {})
        if status != 200 or body.get('progress') != saved_progress or body.get('revision') != 1:
            fail('A second browser must receive the saved level status and results, got {}: {}.'.format(status, body))

        for _ in range(5):
            status, body = request_json(opener, 'login', {'login': 'player01', 'password': '000000'})
            if status != 401:
                fail('Incorrect password must be rejected with HTTP 401 before the limit is reached.')

        status, body = request_json(opener, 'login', {'login': 'player01', 'password': '000000'})
        if status != 429:
            fail('Six failed login attempts in the rate-limit window must be rejected with HTTP 429.')

        status, body = request_json(opener, 'login', {'login': 'player01', 'password': '123456'})
        if status != 429:
            fail('The correct password must also be rejected while the account rate limit is active.')

        print('PASS: registration, login, and cross-browser progress restoration')
    finally:
        server.terminate()
        try:
            server.wait(timeout=3)
        except subprocess.TimeoutExpired:
            server.kill()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('FAIL: {}'.format(error), file=sys.stderr)
        sys.exit(1)
