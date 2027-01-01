"""Actual Bash archive builder tests; optional disposable MariaDB integration."""
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import tempfile
import time
import unittest
import zipfile

ROOT = Path(os.environ.get('BASHBACKUP_CHECKOUT', Path(__file__).resolve().parents[1]))
SOURCE = Path(os.environ.get('BASHBACKUP_SOURCE', ROOT / 'src/bb'))
YQ = os.environ.get('BASHBACKUP_YQ', shutil.which('yq') or '')
SEVENZIP = os.environ.get('BASHBACKUP_7ZIP', shutil.which('7zz') or shutil.which('7z') or '')
MARIADB = os.environ.get('BASHBACKUP_MARIADB_BASE', '')


class BuildFixture:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='bb-builder-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / 'bin'
        self.jobs = self.root / 'jobs'
        self.work = self.root / 'work'
        self.data = self.root / 'input'
        self.out = self.root / 'archives'
        for path in (self.bin, self.jobs, self.work, self.data, self.out):
            path.mkdir(mode=0o700)
        self.script = self.root / 'bb'
        shutil.copyfile(SOURCE, self.script)
        self.script.chmod(0o755)
        (self.bin / 'yq').symlink_to(YQ)
        (self.bin / 'jq').symlink_to(shutil.which('jq'))
        (self.bin / '7zz').symlink_to(SEVENZIP)
        self.secret = 'Synthetic archive "quotes" $;[] \\ password'
        self.database_secret = 'Synthetic DB "quotes" #; \\ tab\tpassword'
        self.job = {'name': 'fixture', 'backup': {'paths': [str(self.data)], 'exclude': ['*.skip']},
            'archive': {'password': self.secret, 'directory': str(self.out), 'keep': 2}}
        self.env = dict(os.environ, PATH=str(self.bin) + ':' + os.environ['PATH'],
            TMPDIR=str(self.work), PYTHONDONTWRITEBYTECODE='1')
        self.payload = b'file data\x00\xff\n' * 30
        (self.data / 'keep file.txt').write_bytes(self.payload)
        (self.data / 'omit.skip').write_text('excluded')
        (self.data / 'Thumbs.db').write_text('excluded')

    def build(self, publish=True, rotate=False, setup=''):
        config = self.jobs / 'job.yaml'
        config.write_text(json.dumps(self.job))
        config.chmod(0o600)
        commands = ['source "$1"', 'bb_load_job "$2" || exit $?']
        if setup:
            commands.append(setup)
        commands.append('bb_build_archive || exit $?')
        if publish:
            commands.append('bb_publish_archive || exit $?')
        if rotate:
            commands.append('bb_rotate_archives || exit $?')
        harness = '; '.join(commands)
        result = subprocess.run(['bash', '-c', harness, '_', str(self.script), str(config)],
            env=self.env, capture_output=True, text=True, cwd='/', timeout=15)
        self.assertNotIn(self.secret, result.stdout + result.stderr)
        self.assertNotIn(self.database_secret, result.stdout + result.stderr)
        self.assertEqual(list(self.work.iterdir()), [], 'Private archive workspace leaked')
        return result

    def extract(self, archive, exclusions=()):
        target = self.root / 'extracted'
        result = subprocess.run([SEVENZIP, 'x', '-y', '-o' + str(target), str(archive), *exclusions],
            input=(self.secret + '\n').encode(), capture_output=True,
            start_new_session=True, timeout=8)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
        self.assertNotIn(self.secret.encode(), result.stdout + result.stderr)
        return target

    def previous(self):
        previous = []
        for stamp in ('20200101-010101', '20200102-010101', '20200103-010101'):
            path = self.out / f'fixture_{stamp}.zip'
            path.write_bytes(b'previous successful fixture')
            previous.append(path)
        return previous


class ArchiveBuilderTests(BuildFixture, unittest.TestCase):
    def test_encrypted_files_exclusions_layout_and_symbolic_links(self):
        outside = self.root / 'outside.txt'
        outside.write_text('must not follow this symlink')
        outside.chmod(0o640)
        (self.data / 'outside-link').symlink_to('../outside.txt')
        (self.data / 'link').symlink_to('keep file.txt')
        (self.data / 'empty').mkdir()
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        archives = list(self.out.glob('*.zip'))
        self.assertEqual(len(archives), 1)
        with zipfile.ZipFile(archives[0]) as archive:
            link = archive.getinfo(str(self.data.relative_to('/') / 'outside-link'))
            self.assertTrue(stat.S_ISLNK(link.external_attr >> 16))
            self.assertEqual(link.file_size, len('../outside.txt'))
        target = self.extract(archives[0], ['-xr!outside-link']) / self.data.relative_to('/')
        self.assertEqual((target / 'keep file.txt').read_bytes(), self.payload)
        self.assertFalse((target / 'omit.skip').exists())
        self.assertFalse((target / 'Thumbs.db').exists())
        self.assertTrue((target / 'empty').is_dir())
        self.assertTrue((target / 'link').is_symlink())
        self.assertEqual(os.readlink(target / 'link'), 'keep file.txt')
        self.assertEqual(outside.stat().st_mode & 0o777, 0o640)
        self.assertEqual(outside.read_text(), 'must not follow this symlink')

    def test_explicit_plain_archive_and_read_only_directory_cleanup(self):
        self.job['archive'] = {'encryption': 'none', 'directory': str(self.out), 'keep': 2}
        self.data.chmod(0o555)
        self.addCleanup(self.data.chmod, 0o700)
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        target = self.extract(next(self.out.glob('*.zip'))) / self.data.relative_to('/')
        self.assertEqual((target / 'keep file.txt').read_bytes(), self.payload)
        with zipfile.ZipFile(next(self.out.glob('*.zip'))) as archive:
            info = archive.getinfo(str(self.data.relative_to('/')) + '/')
            self.assertEqual((info.external_attr >> 16) & 0o777, 0o555)
        self.addCleanup(target.chmod, 0o700)

    def test_success_only_retention_and_other_files_are_preserved(self):
        old = self.previous()
        unrelated = self.out / 'fixture_notes.zip'
        unrelated.write_bytes(b'not a timestamped archive')
        (self.out / 'other_20200101-000000.zip').write_bytes(b'other job')
        result = self.build(rotate=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(old[0].exists())
        self.assertFalse(old[1].exists())
        self.assertTrue(old[2].exists())
        self.assertTrue(unrelated.exists())
        self.assertTrue((self.out / 'other_20200101-000000.zip').exists())
        self.assertEqual(len(list(self.out.glob('fixture_20*.zip'))), 2)

    def test_child_archive_arguments_and_environment_exclude_passwords(self):
        wrapper = self.bin / '7zz'
        wrapper.unlink()
        wrapper.write_text('#!' + os.sys.executable + '''
import json, os
from pathlib import Path
job = json.loads(Path(os.environ['BB_TEST_JOB']).read_text())
secrets = [job['archive']['password']]
for secret in secrets:
    value = secret.encode()
    assert value not in Path('/proc/self/cmdline').read_bytes()
    assert value not in Path('/proc/self/environ').read_bytes()
    assert value not in Path('/proc/' + str(os.getppid()) + '/cmdline').read_bytes()
with open(os.environ['BB_TEST_RECEIPTS'], 'a') as receipt:
    receipt.write(os.sys.argv[1] + '\\n')
os.execv(os.environ['BASHBACKUP_7ZIP'], [os.environ['BASHBACKUP_7ZIP'], *os.sys.argv[1:]])
''')
        wrapper.chmod(0o755)
        receipts = self.root / 'archive-calls'
        self.env.update(BB_TEST_JOB=str(self.jobs / 'job.yaml'), BB_TEST_RECEIPTS=str(receipts),
                        BASHBACKUP_7ZIP=SEVENZIP)
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(receipts.read_text().splitlines(), ['a', 't', 't'])

    def test_existing_same_named_archive_is_not_replaced(self):
        date = self.bin / 'date'
        date.write_text('#!/bin/bash\nprintf "20270101-000000-000000000\\n"\n')
        date.chmod(0o755)
        first = self.build()
        self.assertEqual(first.returncode, 0, first.stderr)
        archive = next(self.out.glob('*.zip'))
        original = archive.read_bytes()
        second = self.build()
        self.assertNotEqual(second.returncode, 0)
        self.assertIn('Refusing to replace', second.stderr)
        self.assertEqual(archive.read_bytes(), original)
        self.assertEqual(list(self.out.iterdir()), [archive])

    def test_empty_successful_dump_is_rejected(self):
        old = self.previous()
        stub = self.bin / 'mariadb-dump'
        stub.write_text('#!/bin/bash\nif [[ $1 == --no-defaults ]]; then echo MariaDB; exit 0; fi\ntouch "$BB_TEST_DUMP_RAN"\nexit 0\n')
        stub.chmod(0o755)
        self.env['BB_TEST_DUMP_RAN'] = str(self.root / 'dump-ran')
        self.job['database'] = {'name': 'fixture', 'user': 'backup', 'password': self.database_secret}
        result = self.build(rotate=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.root / 'dump-ran').exists())
        self.assertTrue(all(path.exists() for path in old))
        self.assertEqual(len(list(self.out.iterdir())), len(old))

    def test_archive_failure_preserves_old_backups_and_removes_partials(self):
        old = self.previous()
        (self.bin / '7zz').unlink()
        (self.bin / '7zz').write_text('#!/bin/bash\nexit 2\n')
        (self.bin / '7zz').chmod(0o755)
        result = self.build(rotate=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(all(path.exists() for path in old))
        self.assertEqual(sorted(path.name for path in self.out.iterdir()), sorted(path.name for path in old))

    def test_corruption_between_creation_and_validation_prevents_publication(self):
        old = self.previous()
        (self.bin / '7zz').unlink()
        (self.bin / '7zz').write_text('''#!/bin/bash
if [[ $1 == t ]]; then
    printf corrupt > "$2"
fi
exec "$BASHBACKUP_7ZIP" "$@"
''')
        (self.bin / '7zz').chmod(0o755)
        self.env['BASHBACKUP_7ZIP'] = SEVENZIP
        result = self.build(rotate=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('validation failed', result.stderr)
        self.assertTrue(all(path.exists() for path in old))
        self.assertEqual(len(list(self.out.iterdir())), len(old))

    def test_missing_sources_special_files_and_unprepared_snapshot_are_fail_closed(self):
        old = self.previous()
        self.job['backup']['paths'] = [str(self.data / 'missing')]
        self.assertNotEqual(self.build().returncode, 0)
        fifo = self.data / 'named-pipe'
        os.mkfifo(fifo)
        self.job['backup']['paths'] = [str(self.data)]
        self.assertNotEqual(self.build().returncode, 0)
        del self.job['backup']
        self.job['prepare'] = {'command': ['/usr/local/sbin/rpcn-backup', 'snapshot'], 'source_from_stdout': True}
        result = self.build()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('refusing an empty snapshot backup', result.stderr)
        self.assertTrue(all(path.exists() for path in old))

    def test_directory_file_overlap_collision_is_not_followed(self):
        # A symlink selected with an explicit descendant must not redirect staging.
        external = self.root / 'external'
        external.mkdir()
        (external / 'file.txt').write_text('external source')
        (self.data / 'linked-dir').symlink_to(external, target_is_directory=True)
        self.job['backup']['paths'].append(str(self.data / 'linked-dir/file.txt'))
        result = self.build()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((external / 'file.txt').read_text(), 'external source')
        self.assertEqual(list(self.out.iterdir()), [])

    def test_database_dump_failure_removes_credentials_and_never_rotates(self):
        old = self.previous()
        stub = self.bin / 'mariadb-dump'
        stub.write_text('#!/bin/bash\nif [[ $1 == --no-defaults ]]; then echo MariaDB; exit 0; fi\ntouch "$BB_TEST_DUMP_RAN"\nprintf partial-sql\nexit 9\n')
        stub.chmod(0o755)
        self.env['BB_TEST_DUMP_RAN'] = str(self.root / 'dump-ran')
        self.job['database'] = {'name': 'fixture', 'user': 'backup', 'password': self.database_secret}
        result = self.build(rotate=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Database dump failed', result.stderr)
        self.assertTrue((self.root / 'dump-ran').exists())
        self.assertTrue(all(path.exists() for path in old))


@unittest.skipUnless(MARIADB, 'Set BASHBACKUP_MARIADB_BASE for the isolated real database round trip')
class MariaDbRoundTripTests(BuildFixture, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Path(MARIADB)
        cls.server_temp = tempfile.TemporaryDirectory(prefix='bb-db-roundtrip-')
        cls.server_root = Path(cls.server_temp.name)
        data = cls.server_root / 'data'
        data.mkdir()
        init = subprocess.run([str(cls.base / 'bin/mariadb-install-db'), '--no-defaults',
            '--basedir=' + str(cls.base), '--datadir=' + str(data),
            '--auth-root-authentication-method=normal', '--skip-test-db'], capture_output=True, timeout=30)
        if init.returncode:
            cls.server_temp.cleanup()
            raise RuntimeError('Cannot initialize disposable MariaDB: ' + init.stderr.decode(errors='replace'))
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            cls.port = sock.getsockname()[1]
        cls.server_log = open(cls.server_root / 'server.log', 'wb')
        server_binary = cls.base / 'bin/mariadbd'
        if not server_binary.is_file():
            server_binary = cls.base / 'sbin/mariadbd'
        cls.server = subprocess.Popen([str(server_binary), '--no-defaults',
            '--basedir=' + str(cls.base), '--datadir=' + str(data),
            '--plugin-dir=' + str(cls.base / 'lib/mysql/plugin'),
            '--socket=' + str(cls.server_root / 'server.sock'), '--pid-file=' + str(cls.server_root / 'server.pid'),
            '--bind-address=127.0.0.1', '--port=' + str(cls.port), '--skip-log-bin',
            '--innodb-buffer-pool-size=32M', '--performance-schema=OFF', '--max-connections=10'],
            stdout=cls.server_log, stderr=subprocess.STDOUT)
        cls.client = [str(cls.base / 'bin/mariadb'), '--no-defaults', '--host=127.0.0.1',
            '--port=' + str(cls.port), '--user=root', '--batch', '--skip-column-names']
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                probe = subprocess.run(cls.client, input=b'SELECT 1;', capture_output=True, timeout=2)
                if probe.returncode == 0:
                    return
                if cls.server.poll() is not None:
                    break
                time.sleep(0.1)
            raise RuntimeError('Disposable MariaDB did not become ready')
        except BaseException:
            cls.stop_server()
            raise

    @classmethod
    def stop_server(cls):
        if cls.server.poll() is None:
            cls.server.terminate()
            try:
                cls.server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                cls.server.kill()
                cls.server.wait()
        cls.server_log.close()
        cls.server_temp.cleanup()

    @classmethod
    def tearDownClass(cls):
        cls.stop_server()

    def query(self, sql):
        result = subprocess.run(self.client, input=sql.encode(), capture_output=True, timeout=8)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
        return result.stdout.decode().strip()

    def install_dump_probe(self):
        wrapper = self.bin / 'mariadb-dump'
        wrapper.write_text('#!' + os.sys.executable + '''
import json, os, stat
from pathlib import Path
job = json.loads(Path(os.environ['BB_TEST_JOB']).read_text())
if os.sys.argv[1:] == ['--no-defaults', '--version']:
    os.execv(os.environ['BB_TEST_REAL_DUMP'], [os.environ['BB_TEST_REAL_DUMP'], *os.sys.argv[1:]])
assert os.sys.argv[1].startswith('--defaults-file=')
credential = Path(os.sys.argv[1].split('=', 1)[1])
assert credential.stat().st_mode & 0o777 == 0o600
assert credential.stat().st_uid == os.geteuid()
assert credential.parent.stat().st_mode & 0o777 == 0o700
for secret in (job['archive'].get('password'), job['database']['password']):
    if secret:
        value = secret.encode()
        assert value not in Path('/proc/self/cmdline').read_bytes()
        assert value not in Path('/proc/self/environ').read_bytes()
        assert value not in Path('/proc/' + str(os.getppid()) + '/cmdline').read_bytes()
Path(os.environ['BB_TEST_DUMP_RECEIPT']).write_text('private option file verified')
os.execv(os.environ['BB_TEST_REAL_DUMP'], [os.environ['BB_TEST_REAL_DUMP'], *os.sys.argv[1:]])
''')
        wrapper.chmod(0o755)
        self.dump_receipt = self.root / 'dump-receipt'
        self.env.update(BB_TEST_JOB=str(self.jobs / 'job.yaml'),
                        BB_TEST_DUMP_RECEIPT=str(self.dump_receipt),
                        BB_TEST_REAL_DUMP=str(self.base / 'bin/mariadb-dump'))

    def prepare_database(self, encrypted):
        self.install_dump_probe()
        escaped = self.database_secret.replace('\\', '\\\\').replace("'", "\\'")
        self.query("SET sql_mode=''; DROP DATABASE IF EXISTS bb_fixture; CREATE DATABASE bb_fixture; "
            "DROP USER IF EXISTS 'backup'@'127.0.0.1'; "
            "CREATE USER 'backup'@'127.0.0.1' IDENTIFIED BY '" + escaped + "'; "
            "GRANT ALL PRIVILEGES ON *.* TO 'backup'@'127.0.0.1'; "
            "CREATE TABLE bb_fixture.payload (id INT PRIMARY KEY, data LONGBLOB); "
            "INSERT INTO bb_fixture.payload VALUES (1, UNHEX('00FF48656C6C6F')), (2, UNHEX('DEADBEEF')); "
            "CREATE FUNCTION bb_fixture.plus_one(x INT) RETURNS INT DETERMINISTIC RETURN x + 1;")
        self.job['database'] = {'name': 'bb_fixture', 'user': 'backup', 'password': self.database_secret,
            'host': '127.0.0.1', 'port': self.port}
        if not encrypted:
            self.job['archive'] = {'encryption': 'none', 'directory': str(self.out), 'keep': 2}

    def round_trip(self, encrypted):
        self.prepare_database(encrypted)
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.dump_receipt.read_text(), 'private option file verified')
        restored = self.extract(next(self.out.glob('*.zip')))
        sql = (restored / 'database/bb_fixture.sql').read_text()
        self.assertIn('CREATE TABLE', sql)
        self.query('DROP DATABASE bb_fixture;')
        self.query(sql)
        self.assertEqual(self.query('SELECT GROUP_CONCAT(HEX(data) ORDER BY id) FROM bb_fixture.payload;'),
            '00FF48656C6C6F,DEADBEEF')
        self.assertEqual(self.query('SELECT bb_fixture.plus_one(4);'), '5')
        self.assertEqual((restored / self.data.relative_to('/') / 'keep file.txt').read_bytes(), self.payload)

    def test_encrypted_database_and_files_restore_into_real_server(self):
        self.round_trip(True)

    def test_plain_database_and_files_restore_into_real_server(self):
        self.round_trip(False)


if __name__ == '__main__':
    unittest.main(verbosity=2)
