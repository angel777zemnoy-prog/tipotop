#!/usr/bin/env python3
"""Offline MySQL 8 migration packages. Standard library only; see README.md."""
import os
from pathlib import Path
import re
import stat
import contextlib
import datetime
import hashlib
import json
import tempfile
import zipfile
import zlib
import subprocess
import argparse
import sys


class Client:
    """Executable paths are an internal test seam, not CLI options."""
    def __init__(self, defaults, *, _mysql='mysql', _mysqldump='mysqldump'):
        self.defaults = private_defaults(defaults)
        self.mysql = _mysql
        self.mysqldump = _mysqldump

    def run(self, executable, options, *, output, input_file=None, data=None, timeout=120):
        private_defaults(self.defaults)
        args = [executable, '--defaults-file=' + str(self.defaults), '--no-login-paths', *options]
        # Do not inherit password/connection overrides. Credentials stay in the file.
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(('MYSQL', 'MARIADB', 'LIBMYSQL'))}
        try:
            result = subprocess.run(args, stdin=input_file, input=data, stdout=output,
                                    stderr=subprocess.DEVNULL, env=env, timeout=timeout,
                                    check=False)
        except (OSError, subprocess.SubprocessError):
            raise Error('MySQL client failed or timed out; diagnostics suppressed to protect secrets.') from None
        if result.returncode:
            raise Error('MySQL client failed; diagnostics suppressed to protect secrets.')

    def query(self, sql):
        with tempfile.TemporaryFile() as output:
            self.run(self.mysql, ['--batch', '--raw', '--skip-column-names',
                                 '--default-character-set=utf8mb4', '--database=information_schema',
                                 '--init-command=SET SESSION time_zone=\'+00:00\''],
                     output=output, data=(sql + ';\n').encode())
            if output.tell() > 4 * CHUNK:
                raise Error('Metadata response too large.')
            output.seek(0)
            try:
                return [line.split('\t') for line in output.read().decode('utf-8').splitlines()]
            except UnicodeError:
                raise Error('Invalid metadata encoding.') from None

    def version(self, executable):
        with tempfile.TemporaryFile() as output:
            self.run(executable, ['--version'], output=output)
            output.seek(0)
            text = output.read(4096).decode('utf-8', errors='replace')
        match = re.search(r'Ver (8\.(?:0|4)\.\d+)(?=\s|$)', text)
        if not match or 'mariadb' in text.lower():
            raise Error('Only Oracle MySQL 8.0/8.4 clients are supported.')
        return match[1]

CHUNK = 1024 * 1024
UUID_PATTERN = r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'


def validate_manifest(m):
    try:
        if type(m['format']) is not int or m['format'] != 1:
            raise ValueError()
        database_name(m['database'])
        if not re.fullmatch(UUID_PATTERN, m['source_uuid']):
            raise ValueError()
        if not re.fullmatch(r'8\.(?:0|4)\.\d+', m['source_version']):
            raise ValueError()
        datetime.datetime.strptime(m['created_utc'], '%Y-%m-%dT%H:%M:%SZ')
        for key in ('charset', 'collation'):
            database_name(m[key])
        if type(m['sql_bytes']) is not int or m['sql_bytes'] <= 0:
            raise ValueError()
        if not re.fullmatch(r'[0-9a-f]{64}', m['sql_sha256']):
            raise ValueError()
        inv = m['inventory']
        if set(inv) != {'tables', 'views', 'routines', 'triggers', 'events'}:
            raise ValueError()
        for key in inv:
            if not isinstance(inv[key], list):
                raise ValueError()
            names = []
            for entry in inv[key]:
                if key == 'tables':
                    database_name(entry['name'])
                    if entry['engine'] != 'InnoDB' or type(entry['rows']) is not int or entry['rows'] < 0:
                        raise ValueError()
                    names.append(entry['name'])
                elif key == 'routines':
                    database_name(entry['name'])
                    if entry['type'] not in ('PROCEDURE', 'FUNCTION'):
                        raise ValueError()
                    names.append((entry['name'], entry['type']))
                else:
                    names.append(database_name(entry))
            if len(set(names)) != len(names):
                raise ValueError()
        if set(m['tools']) != {'mysql', 'mysqldump'}:
            raise ValueError()
        for version in m['tools'].values():
            if not re.fullmatch(r'8\.(?:0|4)\.\d+', version):
                raise ValueError()
    except (KeyError, TypeError, ValueError, AttributeError):
        raise Error('Invalid/incomplete manifest or unsupported package format/version.') from None
    return m


@contextlib.contextmanager
def verified_package(path):
    """CRC-check every member, then stream SQL to a private temporary file."""
    with tempfile.TemporaryDirectory(prefix='mysql-transfer-') as tmp:
        sql = Path(tmp) / 'database.sql'
        try:
            with zipfile.ZipFile(path) as z:
                entries = z.infolist()
                if len(entries) != 2 or {x.filename for x in entries} != {'database.sql', 'manifest.json'}:
                    raise Error('Package must contain exactly database.sql and manifest.json.')
                if any(x.flag_bits & 1 or x.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) for x in entries):
                    raise Error('Unsupported ZIP encoding.')
                if z.getinfo('manifest.json').file_size > 4 * CHUNK:
                    raise Error('Manifest too large.')
                if z.testzip() is not None:
                    raise Error('ZIP CRC verification failed.')
                m = validate_manifest(json.loads(z.read('manifest.json')))
                if z.getinfo('database.sql').file_size != m['sql_bytes']:
                    raise Error('SQL size mismatch.')
                digest = hashlib.sha256()
                with z.open('database.sql') as src, sql.open('xb') as out:
                    os.chmod(sql, 0o600)
                    while block := src.read(CHUNK):
                        digest.update(block)
                        out.write(block)
                if digest.hexdigest() != m['sql_sha256']:
                    raise Error('SQL SHA-256 mismatch.')
        except (OSError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, ValueError, UnicodeError, NotImplementedError):
            raise Error('Unreadable or corrupt migration package.') from None
        yield m, sql


def version_tuple(value):
    if not isinstance(value, str) or not re.fullmatch(r'8\.(?:0|4)\.\d+', value):
        raise Error('Only Oracle MySQL 8.0/8.4 release versions are supported.')
    return tuple(map(int, value.split('.')))


def identity(client):
    rows = client.query('SELECT @@server_uuid, @@version, @@event_scheduler')
    if len(rows) != 1 or len(rows[0]) != 3:
        raise Error('Invalid server identity.')
    uuid, version, scheduler = rows[0]
    if not re.fullmatch(UUID_PATTERN, uuid):
        raise Error('Missing/invalid MySQL server_uuid.')
    version_tuple(version)
    return uuid, version, scheduler


def inventory(client, database):
    database_name(database)
    inv = dict(tables=[], views=[], routines=[], triggers=[], events=[])
    rows = client.query("SELECT TABLE_NAME, TABLE_TYPE, COALESCE(ENGINE, '') FROM information_schema.TABLES "
                        f"WHERE TABLE_SCHEMA='{database}' ORDER BY TABLE_NAME")
    for name, kind, engine in rows:
        database_name(name)
        if kind == 'VIEW':
            inv['views'].append(name)
        elif kind == 'BASE TABLE' and engine == 'InnoDB':
            count = client.query(f'SELECT COUNT(*) FROM `{database}`.`{name}`')
            if len(count) != 1 or len(count[0]) != 1 or not re.fullmatch(r'[0-9]+', count[0][0]):
                raise Error('Cannot obtain exact row count.')
            inv['tables'].append(dict(name=name, engine=engine, rows=int(count[0][0])))
        else:
            raise Error('Only InnoDB base tables and views are supported.')
    for key, table, column, filter_column in [
        ('routines', 'ROUTINES', 'ROUTINE_NAME, ROUTINE_TYPE', 'ROUTINE_SCHEMA'),
        ('triggers', 'TRIGGERS', 'TRIGGER_NAME', 'TRIGGER_SCHEMA'),
        ('events', 'EVENTS', 'EVENT_NAME', 'EVENT_SCHEMA'),
    ]:
        rows = client.query(f'SELECT {column} FROM information_schema.{table} '
                            f"WHERE {filter_column}='{database}' ORDER BY {column}")
        for row in rows:
            database_name(row[0])
            inv[key].append(dict(name=row[0], type=row[1]) if key == 'routines' else row[0])
    return inv


def export_database(client, database, output, *, source_quiesced=False):
    database_name(database)
    output = safe_output(output)
    if not source_quiesced:
        raise Error('Stop all source writes/DDL/events first, then acknowledge --source-quiesced.')
    uuid, version, _ = identity(client)
    tools = dict(mysql=client.version(client.mysql), mysqldump=client.version(client.mysqldump))
    if any(version_tuple(v)[:2] != version_tuple(version)[:2] or version_tuple(v) < version_tuple(version)
           for v in tools.values()):
        raise Error('Clients must be the same MySQL release family and not older than the source.')
    schema = client.query('SELECT DEFAULT_CHARACTER_SET_NAME, DEFAULT_COLLATION_NAME '
                          f"FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='{database}'")
    if len(schema) != 1 or len(schema[0]) != 2:
        raise Error('Source schema missing or invisible.')
    charset, collation = map(database_name, schema[0])
    before = inventory(client, database)
    # Private staging under destination filesystem; publish only verified complete ZIP.
    with tempfile.TemporaryDirectory(prefix='.mysql-export-', dir=output.parent) as tmp:
        sql = Path(tmp) / 'database.sql'
        with sql.open('xb') as dump:
            os.chmod(sql, 0o600)
            client.run(client.mysqldump, [
                '--single-transaction', '--quick', '--routines', '--triggers', '--events',
                '--tz-utc', '--hex-blob', '--default-character-set=utf8mb4',
                '--set-gtid-purged=OFF', '--no-tablespaces', '--column-statistics=0',
                '--skip-add-drop-table', '--skip-add-locks', '--skip-disable-keys',
                '--no-create-db', '--databases', database,
            ], output=dump, timeout=86400)
        if inventory(client, database) != before or identity(client)[:2] != (uuid, version):
            raise Error('Source changed during export; no package published.')
        digest = hashlib.sha256()
        size = 0
        with sql.open('rb') as stream:
            while block := stream.read(CHUNK):
                digest.update(block)
                size += len(block)
        meta = validate_manifest(dict(
            format=1, database=database, source_uuid=uuid, source_version=version,
            created_utc=datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
            sql_sha256=digest.hexdigest(), sql_bytes=size, inventory=before,
            charset=charset, collation=collation, tools=tools,
        ))
        staged = Path(tmp) / 'package.zip'
        with zipfile.ZipFile(staged, 'x', compression=zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            os.chmod(staged, 0o600)
            z.write(sql, 'database.sql')
            z.writestr('manifest.json', json.dumps(meta, ensure_ascii=True, sort_keys=True))
        with verified_package(staged):
            pass
        safe_output(output)
        with staged.open('rb') as stream:
            os.fsync(stream.fileno())
        # Atomic no-clobber publication; unlike rename(), link() cannot replace a raced-in file.
        os.link(staged, output)
        directory = os.open(output.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    return meta


def target_preflight(client, meta):
    uuid, version, scheduler = identity(client)
    if uuid == meta['source_uuid']:
        raise Error('Target server_uuid equals source; restore forbidden.')
    source_version = version_tuple(meta['source_version'])
    if version_tuple(version)[:2] != source_version[:2] or version_tuple(version) < source_version:
        raise Error('Target must use the same release family, at least the source patch version.')
    if version_tuple(client.version(client.mysql))[:2] != version_tuple(version)[:2]:
        raise Error('mysql client and target release families differ.')
    if scheduler not in ('OFF', 'DISABLED'):
        raise Error('Target event_scheduler must be OFF/DISABLED before restore.')
    database = meta['database']
    if client.query(f"SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='{database}'"):
        raise Error('Target database already exists; no overwrite permitted.')
    return uuid


def restore_database(client, package_path, database, *, execute=False, confirm=None):
    database_name(database)
    # No client invocation (including --version) until full CRC/SHA/manifest validation.
    with verified_package(package_path) as (meta, sql):
        if database != meta['database']:
            raise Error('Source and target database names must match exactly; renaming is forbidden.')
        if execute and confirm != database:
            raise Error('--execute requires --confirm with the exact database name.')
        uuid = target_preflight(client, meta)
        if not execute:
            return 'preflight'
        if target_preflight(client, meta) != uuid:
            raise Error('Target identity changed; aborting.')
        # Atomic absent-name claim. Never use IF NOT EXISTS; a race must fail.
        client.query(f'CREATE DATABASE `{database}` CHARACTER SET {meta["charset"]} COLLATE {meta["collation"]}')
        try:
            with sql.open('rb') as stream, tempfile.TemporaryFile() as output:
                client.run(client.mysql, [
                    '--binary-mode', '--local-infile=0', '--skip-force', '--skip-reconnect',
                    '--default-character-set=utf8mb4', '--database=' + database,
                    '--init-command=SET SESSION time_zone=\'+00:00\'',
                ], output=output, input_file=stream, timeout=86400)
            current = identity(client)
            if current[0] != uuid or current[2] not in ('OFF', 'DISABLED'):
                raise Error('Target identity or event scheduler changed.')
            if inventory(client, database) != meta['inventory']:
                raise Error('Restored inventory or exact row counts differ from the package.')
            schema = client.query('SELECT DEFAULT_CHARACTER_SET_NAME, DEFAULT_COLLATION_NAME '
                                  f"FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='{database}'")
            if schema != [[meta['charset'], meta['collation']]]:
                raise Error('Restored schema charset/collation mismatch.')
        except (Error, OSError):
            raise Error('Restore/verification failed; target may be partial. No DROP or automatic cleanup performed.') from None
    return 'restored'


class Error(Exception):
    """Safe user-facing error (never raw client diagnostics)."""


def database_name(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,63}', value, re.ASCII):
        raise Error('Database must be an ASCII identifier, 1..64 characters.')
    return value


def private_defaults(path):
    path = Path(path).absolute()
    try:
        info = path.lstat()
    except OSError:
        raise Error('Cannot read private defaults file.') from None
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) not in (0o400, 0o600):
        raise Error('Defaults file must be owned by this user, regular, nonsymlink, mode 0400/0600.')
    if path.resolve() != path:
        raise Error('Defaults path must not traverse symlinks.')
    # Restrict to connection options. Dump filters/force/init-command/includes can
    # silently omit rows or run SQL and must never be inherited from defaults.
    allowed = {'user', 'password', 'host', 'port', 'socket', 'protocol',
               'ssl-mode', 'ssl-ca', 'ssl-capath', 'ssl-cert', 'ssl-key',
               'ssl-cipher', 'tls-version', 'tls-ciphersuites', 'connect-timeout'}
    try:
        if info.st_size > 65536:
            raise Error('Defaults file is too large.')
        section = False
        seen = set()
        for raw in path.read_text(encoding='utf-8').splitlines():
            line = raw.strip()
            if not line or line.startswith(('#', ';')):
                continue
            if line == '[client]' and not section:
                section = True
                continue
            key, separator, value = line.partition('=')
            key = key.strip()
            if not section or not separator or key not in allowed or key in seen or not value.strip():
                raise Error('Defaults must contain only one [client] group with unique connection key=value options.')
            seen.add(key)
        if not section or 'user' not in seen:
            raise Error('Defaults file must explicitly specify [client] and user; no assumed local credentials.')
    except (OSError, UnicodeError):
        raise Error('Cannot read private defaults file.') from None
    return path


def safe_output(path):
    path = Path(path).absolute()
    if path.exists() or path.is_symlink():
        raise Error('Output already exists; refusing overwrite.')
    if path.parent.resolve() != path.parent or not path.parent.is_dir():
        raise Error('Output parent must exist and must not traverse symlinks.')
    for parent in (path.parent, *path.parent.parents):
        if (parent / '.git').exists():
            raise Error('Output inside a Git worktree is forbidden.')
    return path


class SafeParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally repeats unknown argument values, possibly a secret.
        self.print_usage(sys.stderr)
        self.exit(2, 'ERROR: invalid arguments; use --help. Passwords are accepted only in the private defaults file.\n')


def main(argv=None):
    parser = SafeParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest='command', required=True)
    export = commands.add_parser('export', allow_abbrev=False, help='Create complete private migration ZIP')
    export.add_argument('--defaults-file', required=True)
    export.add_argument('--database', required=True)
    export.add_argument('--output', required=True)
    export.add_argument('--source-quiesced', action='store_true')
    verify = commands.add_parser('verify', allow_abbrev=False, help='Offline full CRC/SHA validation')
    verify.add_argument('--package', required=True)
    restore = commands.add_parser('restore', allow_abbrev=False, help='Read-only preflight by default')
    restore.add_argument('--defaults-file', required=True)
    restore.add_argument('--database', required=True)
    restore.add_argument('--package', required=True)
    restore.add_argument('--execute', action='store_true')
    restore.add_argument('--confirm')
    args = parser.parse_args(argv)
    try:
        if args.command == 'verify':
            with verified_package(args.package):
                pass
            print('Package CRC, manifest and SQL SHA-256 verified (offline).')
        elif args.command == 'export':
            export_database(Client(args.defaults_file), args.database, args.output,
                            source_quiesced=args.source_quiesced)
            print('Complete migration package verified and published privately.')
        else:
            result = restore_database(Client(args.defaults_file), args.package, args.database,
                                      execute=args.execute, confirm=args.confirm)
            print('Preflight passed; no database created or imported.' if result == 'preflight'
                  else 'Restore completed; inventory and exact row counts verified.')
    except Error as exc:
        print('ERROR: ' + str(exc), file=sys.stderr)
        return 1
    except (OSError, ValueError, zipfile.BadZipFile):
        print('ERROR: local I/O or package operation failed; no automatic database cleanup.', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('ERROR: interrupted; an executing restore may leave a partial database. No cleanup.', file=sys.stderr)
        return 130
    return 0


if __name__ == '__main__':
    sys.exit(main())
