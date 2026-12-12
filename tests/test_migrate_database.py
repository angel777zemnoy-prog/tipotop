"""Synthetic fixtures and mocked clients only; never connects to MySQL."""
import importlib.util
import os
import hashlib
import json
import contextlib
import io
import sys
import subprocess
import zipfile
from unittest import mock
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'tools' / 'migrate_database.py'


def load_module():
    if not SCRIPT.exists():
        raise AssertionError('Migration script not implemented yet')
    spec = importlib.util.spec_from_file_location('migration', SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ValidationTests(unittest.TestCase):
    def test_strict_database_and_private_defaults_and_output(self):
        m = load_module()
        for name in ['tipotop', 'a_01', 'A']:
            self.assertEqual(m.database_name(name), name)
        for name in ['', 'a-b', 'a.b', 'a`', 'я', 'a' * 65, '1abc']:
            with self.assertRaises(m.Error):
                m.database_name(name)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'client.cnf'
            p.write_text('[client]\nuser=synthetic\npassword=SYNTHETIC_NOT_REAL\n')
            p.chmod(0o600)
            self.assertEqual(m.private_defaults(p), p.resolve())
            p.chmod(0o640)
            with self.assertRaises(m.Error):
                m.private_defaults(p)
            p.chmod(0o600)
            link = Path(d) / 'link'
            link.symlink_to(p)
            with self.assertRaises(m.Error):
                m.private_defaults(link)
            with self.assertRaises(m.Error):
                m.safe_output(SCRIPT.parent / 'forbidden.zip')
            target = Path(d) / 'allowed.zip'
            self.assertEqual(m.safe_output(target), target.resolve())
            target.touch()
            with self.assertRaises(m.Error):
                m.safe_output(target)


    def test_defaults_rejects_nonconnection_options_includes_and_extra_groups(self):
        m = load_module()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'client.cnf'
            for content in ['', '[client]\nhost=localhost\n', '[client]\nforce=1\n', '[mysqldump]\nno-data=1\n',
                            '!include /synthetic.cnf\n', '[client]\ninit-command=DROP DATABASE x\n']:
                p.write_text(content)
                p.chmod(0o600)
                with self.assertRaises(m.Error):
                    m.private_defaults(p)


# Complete synthetic SQL fixture, not a production dump.
SQL = b"SET time_zone = '+00:00';\nUSE `sample`;\nCREATE TABLE `items` (`id` int PRIMARY KEY) ENGINE=InnoDB;\nINSERT INTO `items` VALUES (1),(2);\n"
UUID = '12345678-1234-1234-1234-123456789abc'


def manifest():
    return dict(format=1, database='sample', source_uuid=UUID,
                source_version='8.0.36', created_utc='2026-12-12T00:00:00Z',
                sql_sha256=hashlib.sha256(SQL).hexdigest(), sql_bytes=len(SQL),
                charset='utf8mb4', collation='utf8mb4_0900_ai_ci',
                inventory=dict(tables=[dict(name='items', engine='InnoDB', rows=2)],
                               views=[], routines=[], triggers=[], events=[]),
                tools=dict(mysql='8.0.36', mysqldump='8.0.36'))


def package(path, metadata=None, sql=SQL):
    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_STORED) as z:
        z.writestr('manifest.json', json.dumps(metadata if metadata is not None else manifest()))
        z.writestr('database.sql', sql)


class PackageTests(unittest.TestCase):
    def test_verify_extracts_and_cleans_private_sql(self):
        m = load_module()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'fixture.zip'
            package(p)
            with m.verified_package(p) as (meta, sql):
                self.assertEqual(meta, manifest())
                self.assertEqual(sql.read_bytes(), SQL)
                self.assertEqual(sql.stat().st_mode & 0o777, 0o600)
                extracted = sql
            self.assertFalse(extracted.exists())

    def test_rejects_bad_packages_before_client(self):
        m = load_module()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'fixture.zip'
            bad = [dict(manifest(), format=2), dict(manifest(), sql_sha256='0'*64),
                   dict(manifest(), inventory={}), dict(manifest(), sql_bytes=0)]
            for meta in bad:
                package(p, meta)
                with self.assertRaises(m.Error):
                    with m.verified_package(p):
                        self.fail('accepted invalid package')
            package(p)
            content = p.read_bytes().replace(b'VALUES (1),(2)', b'VALUES (3),(4)')
            p.write_bytes(content)
            with self.assertRaises(m.Error):
                with m.verified_package(p):
                    self.fail('accepted CRC corruption')
            package(p)
            with zipfile.ZipFile(p, 'a') as z:
                z.writestr('unexpected.txt', 'synthetic')
            with self.assertRaises(m.Error):
                with m.verified_package(p):
                    self.fail('accepted extra file')


class ClientTests(unittest.TestCase):
    def test_client_version_requires_a_complete_numeric_release_token(self):
        m = load_module()
        with tempfile.TemporaryDirectory() as d:
            cnf = Path(d) / 'client.cnf'
            cnf.write_text('[client]\nuser=synthetic\n')
            cnf.chmod(0o600)
            client = m.Client(cnf)
            for executable in [client.mysql, client.mysqldump]:
                for version in ['8.0.36', '8.4.3']:
                    for suffix in ['', '-malformed', '-custom', '.1', '+custom']:
                        with self.subTest(executable=executable, version=version, suffix=suffix):
                            banner = f'{executable} Ver {version}{suffix} for Synthetic\n'
                            def run(executable, options, *, output):
                                output.write(banner.encode())
                            with mock.patch.object(client, 'run', side_effect=run) as mocked_run:
                                if suffix:
                                    with self.assertRaisesRegex(m.Error, 'Only Oracle MySQL'):
                                        client.version(executable)
                                else:
                                    self.assertEqual(client.version(executable), version)
                                self.assertEqual(mocked_run.call_args.args, (executable, ['--version']))

    def test_client_uses_file_streams_scrubs_environment_and_errors(self):
        m = load_module()
        with tempfile.TemporaryDirectory() as d:
            cnf = Path(d) / 'client.cnf'
            cnf.write_text('[client]\nuser=synthetic\nhost=localhost\n')
            cnf.chmod(0o600)
            client = m.Client(cnf)
            seen = []
            def run(args, **kw):
                seen.append((args, kw))
                self.assertNotIn('MYSQL_PWD', kw['env'])
                self.assertNotEqual(kw['stdout'], -1)  # never buffered PIPE
                self.assertEqual(args[1], '--defaults-file=' + str(cnf))
                self.assertIn('--no-login-paths', args)
                kw['stdout'].write(b'one\ttwo\n')
                return mock.Mock(returncode=0)
            with mock.patch.dict(os.environ, {'MYSQL_PWD': 'SYNTHETIC_NOT_REAL'}), mock.patch.object(m.subprocess, 'run', side_effect=run):
                self.assertEqual(client.query('SELECT 1'), [['one', 'two']])
            with mock.patch.object(m.subprocess, 'run', return_value=mock.Mock(returncode=1)):
                with self.assertRaisesRegex(m.Error, 'failed'):
                    client.query('SELECT 1')
            self.assertTrue(seen)


class FakeClient:
    """Labelled synthetic client: no shell or database calls."""
    mysql = 'synthetic-mysql'
    mysqldump = 'synthetic-mysqldump'

    def __init__(self):
        self.calls = []
        self.uuid = UUID
        self.exists = False
        self.engine = 'InnoDB'
        self.fail_dump = False
        self.scheduler = 'OFF'

    def version(self, executable):
        return '8.0.36'

    def query(self, sql):
        self.calls.append(sql)
        if '@@server_uuid' in sql:
            return [[self.uuid, '8.0.36', self.scheduler]]
        if 'FROM information_schema.SCHEMATA' in sql:
            if 'DEFAULT_CHARACTER_SET_NAME' in sql:
                return [['utf8mb4', 'utf8mb4_0900_ai_ci']]
            return [['sample']] if self.exists else []
        if 'FROM information_schema.TABLES' in sql:
            return [['items', 'BASE TABLE', self.engine]]
        if 'COUNT(*)' in sql:
            return [['2']]
        if any('information_schema.' + table in sql for table in ('ROUTINES', 'TRIGGERS', 'EVENTS')):
            return []
        if sql.startswith('CREATE DATABASE'):
            if self.exists:
                raise RuntimeError('Synthetic race: database exists')
            self.exists = True
            return []
        raise AssertionError('Unexpected synthetic query: ' + sql)

    def run(self, executable, options, *, output, input_file=None, data=None, timeout=120):
        self.calls.append((executable, options))
        if executable == self.mysqldump:
            output.write(SQL)
            if self.fail_dump:
                raise RuntimeError('Synthetic dump failure')
        else:
            assert input_file is not None
            assert input_file.read() == SQL


class ExportTests(unittest.TestCase):
    def test_export_contains_complete_schema_rows_and_manifest(self):
        m = load_module()
        client = FakeClient()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'synthetic.zip'
            m.export_database(client, 'sample', path, source_quiesced=True)
            with m.verified_package(path) as (meta, sql):
                self.assertEqual(sql.read_bytes(), SQL)
                self.assertEqual(meta['inventory'], manifest()['inventory'])
                self.assertEqual(meta['source_uuid'], UUID)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            options = [c[1] for c in client.calls if isinstance(c, tuple)][0]
            for option in ['--single-transaction', '--routines', '--triggers', '--events', '--tz-utc', '--no-create-db', '--skip-add-drop-table', '--set-gtid-purged=OFF']:
                self.assertIn(option, options)
            self.assertEqual(options[-2:], ['--databases', 'sample'])

    def test_export_fails_closed_and_never_publishes_partial(self):
        m = load_module()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'synthetic.zip'
            client = FakeClient()
            with self.assertRaises(m.Error):
                m.export_database(client, 'sample', path, source_quiesced=False)
            self.assertEqual(client.calls, [])
            client.engine = 'MyISAM'
            with self.assertRaises(m.Error):
                m.export_database(client, 'sample', path, source_quiesced=True)
            self.assertFalse(path.exists())
            client.engine = 'InnoDB'
            client.fail_dump = True
            with self.assertRaises(RuntimeError):
                m.export_database(client, 'sample', path, source_quiesced=True)
            self.assertFalse(path.exists())
            self.assertEqual(list(Path(d).iterdir()), [])


class RestoreTests(unittest.TestCase):
    def target(self):
        c = FakeClient()
        c.uuid = 'abcdef12-1234-1234-1234-123456789abc'
        return c

    def test_preflight_is_read_only_then_execute_creates_once_and_verifies(self):
        m = load_module()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'synthetic.zip'
            package(p)
            client = self.target()
            self.assertEqual(m.restore_database(client, p, 'sample'), 'preflight')
            self.assertFalse(any(isinstance(c, tuple) or c.startswith('CREATE') for c in client.calls))
            self.assertEqual(m.restore_database(client, p, 'sample', execute=True, confirm='sample'), 'restored')
            creates = [c for c in client.calls if isinstance(c, str) and c.startswith('CREATE')]
            self.assertEqual(len(creates), 1)
            self.assertNotIn('IF NOT EXISTS', creates[0])
            self.assertFalse(any('DROP' in str(c) for c in client.calls))
            self.assertTrue(any('COUNT(*)' in str(c) for c in client.calls))
            with self.assertRaises(m.Error):
                m.restore_database(client, p, 'sample', execute=True, confirm='sample')

    def test_restore_rejects_bad_archive_before_any_client_call(self):
        m = load_module()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'synthetic.zip'
            package(p, dict(manifest(), format=999))
            client = self.target()
            with self.assertRaises(m.Error):
                m.restore_database(client, p, 'sample')
            self.assertEqual(client.calls, [])

    def test_restore_gates_same_uuid_existing_db_rename_confirmation_scheduler(self):
        m = load_module()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'synthetic.zip'
            package(p)
            for change in ['same_uuid', 'exists', 'rename', 'confirm', 'scheduler']:
                c = self.target()
                if change == 'same_uuid':
                    c.uuid = UUID
                if change == 'exists':
                    c.exists = True
                if change == 'scheduler':
                    c.scheduler = 'ON'
                with self.assertRaises(m.Error, msg=change):
                    m.restore_database(c, p, 'other' if change == 'rename' else 'sample',
                                       execute=True, confirm='wrong' if change == 'confirm' else 'sample')
                self.assertFalse(any(isinstance(call, tuple) or call.startswith('CREATE') for call in c.calls))

    def test_restore_failure_leaves_partial_database_no_cleanup(self):
        m = load_module()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'synthetic.zip'
            package(p)
            c = self.target()
            with mock.patch.object(c, 'run', side_effect=m.Error('Synthetic import failure')):
                with self.assertRaisesRegex(m.Error, 'partial'):
                    m.restore_database(c, p, 'sample', execute=True, confirm='sample')
            self.assertTrue(c.exists)
            self.assertFalse(any('DROP' in str(call) for call in c.calls))


class CommandTests(unittest.TestCase):
    def test_cli_defaults_preflight_verify_is_offline_and_no_secret_arguments(self):
        m = load_module()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'synthetic.zip'
            package(p)
            with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(m, 'Client') as factory:
                self.assertEqual(m.main(['verify', '--package', str(p)]), 0)
                factory.assert_not_called()
            c = FakeClient()
            c.uuid = 'abcdef12-1234-1234-1234-123456789abc'
            with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(m, 'Client', return_value=c):
                self.assertEqual(m.main(['restore', '--defaults-file', '/synthetic.cnf', '--package', str(p), '--database', 'sample']), 0)
            self.assertFalse(c.exists)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                m.main(['restore', '--password', 'SYNTHETIC'])
            self.assertNotEqual(result.exception.code, 0)


    def test_parser_never_echoes_unknown_secret_values(self):
        m = load_module()
        import contextlib
        import io
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            m.main(['restore', '--defaults-file', '/synthetic.cnf', '--database', 'sample',
                    '--package', '/synthetic.zip', '--password', 'SYNTHETIC_SECRET_VALUE'])
        self.assertNotIn('SYNTHETIC_SECRET_VALUE', err.getvalue())


class AdditionalSafetyTests(unittest.TestCase):
    def test_real_subprocess_streams_large_synthetic_output_without_pipe_deadlock(self):
        m = load_module()
        with tempfile.TemporaryDirectory() as d:
            cnf = Path(d) / 'client.cnf'
            cnf.write_text('[client]\nuser=synthetic\n')
            cnf.chmod(0o600)
            executable = Path(d) / 'synthetic_client.py'
            executable.write_text('#!' + sys.executable + '\n'
                                  '# Synthetic mock client; no MySQL connection.\n'
                                  'import sys\n'
                                  'if "--version" in sys.argv:\n'
                                  '    print("mysql Ver 8.0.36 for Synthetic")\n'
                                  'else:\n'
                                  '    sys.stderr.write("SYNTHETIC_NOT_REAL" * 100000)\n'
                                  '    sys.stdout.buffer.write(b"S" * (3 * 1024 * 1024))\n')
            executable.chmod(0o700)
            c = m.Client(cnf, _mysql=str(executable), _mysqldump=str(executable))
            self.assertEqual(c.version(c.mysql), '8.0.36')
            with tempfile.TemporaryFile() as output:
                c.run(c.mysqldump, [], output=output, timeout=10)
                self.assertEqual(output.tell(), 3 * 1024 * 1024)
            with mock.patch.object(m.subprocess, 'run', side_effect=subprocess.TimeoutExpired('synthetic', 1)):
                with self.assertRaises(m.Error):
                    c.query('SELECT 1')

    def test_source_change_never_publishes_and_version_checks_fail_closed(self):
        m = load_module()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'synthetic.zip'
            c = FakeClient()
            original = c.run
            def change(*args, **kwargs):
                original(*args, **kwargs)
                c.engine = 'MyISAM'
            with mock.patch.object(c, 'run', side_effect=change), self.assertRaises(m.Error):
                m.export_database(c, 'sample', p, source_quiesced=True)
            self.assertFalse(p.exists())
            for version in ['5.7.44', '10.11.6-MariaDB', '9.0.1', '8.0.36-malformed']:
                with self.assertRaises(m.Error):
                    m.version_tuple(version)

    def test_restore_namespace_race_fails_without_import_or_drop(self):
        m = load_module()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'synthetic.zip'
            package(p)
            c = FakeClient()
            c.uuid = 'abcdef12-1234-1234-1234-123456789abc'
            original = c.query
            def raced(sql):
                if sql.startswith('CREATE DATABASE'):
                    c.calls.append(sql)
                    raise m.Error('Synthetic competing CREATE won')
                return original(sql)
            with mock.patch.object(c, 'query', side_effect=raced), self.assertRaises(m.Error):
                m.restore_database(c, p, 'sample', execute=True, confirm='sample')
            self.assertFalse(any(isinstance(call, tuple) or 'DROP' in call for call in c.calls))

    def test_missing_truncated_duplicate_members_and_sql_mismatch(self):
        m = load_module()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'synthetic.zip'
            package(p)
            p.write_bytes(p.read_bytes()[:-20])
            with self.assertRaises(m.Error):
                with m.verified_package(p):
                    self.fail('accepted truncated ZIP')
            with zipfile.ZipFile(p, 'w') as z:
                z.writestr('manifest.json', json.dumps(manifest()))
            with self.assertRaises(m.Error):
                with m.verified_package(p):
                    self.fail('accepted missing SQL')
            package(p, sql=SQL.replace(b'(1),(2)', b'(3),(4)'))
            with self.assertRaises(m.Error):
                with m.verified_package(p):
                    self.fail('accepted SHA mismatch despite valid CRC')
            package(p)
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter('ignore', UserWarning)
                with zipfile.ZipFile(p, 'a') as z:
                    z.writestr('database.sql', SQL)
            with self.assertRaises(m.Error):
                with m.verified_package(p):
                    self.fail('accepted duplicate member')


    def test_deflate_corruption_is_safe_error_before_mysql(self):
        m = load_module()
        import struct
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'synthetic.zip'
            with zipfile.ZipFile(p, 'w', compression=zipfile.ZIP_DEFLATED) as z:
                z.writestr('manifest.json', json.dumps(manifest()))
                z.writestr('database.sql', SQL)
            with zipfile.ZipFile(p) as z:
                offset = z.getinfo('database.sql').header_offset
            raw = bytearray(p.read_bytes())
            name_len, extra_len = struct.unpack_from('<HH', raw, offset + 26)
            raw[offset + 30 + name_len + extra_len] = 7  # reserved DEFLATE block type
            p.write_bytes(raw)
            with self.assertRaises(m.Error):
                with m.verified_package(p):
                    self.fail('accepted invalid deflate')


if __name__ == '__main__':
    unittest.main()
