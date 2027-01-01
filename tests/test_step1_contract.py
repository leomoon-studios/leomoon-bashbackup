"""Step 1 specifications and real-tool probes, not a deployed backup runner.

Python/jsonschema are test-only. Runtime implementation remains Bash.
"""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
import zipfile

import jsonschema

ROOT = Path(__file__).resolve().parents[1]
YQ = os.environ.get('BASHBACKUP_YQ', shutil.which('yq') or '')
SEVENZIP = os.environ.get('BASHBACKUP_7ZIP', shutil.which('7zz') or shutil.which('7z') or '')

# Validate the original YAML nodes before JSON conversion drops duplicate keys.
NODE_POLICY = '''
([.. | select(tag == "!!map") |
  ((keys | length) == (keys | unique | length))] | all) and
([... | select(kind == "alias" or anchor != "" or
  (tag != "!!map" and tag != "!!seq" and tag != "!!str" and
   tag != "!!int" and tag != "!!bool" and tag != "!!null"))] | length == 0)
'''


class JobContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not YQ:
            raise RuntimeError('Set BASHBACKUP_YQ to the reviewed Mike Farah yq binary')
        cls.schema = json.loads((ROOT / 'schema/job.schema.json').read_text())
        jsonschema.Draft202012Validator.check_schema(cls.schema)
        cls.validator = jsonschema.Draft202012Validator(cls.schema)

    def parse_fixture(self, text):
        """A test-only parser policy probe; Step 2 implements the actual loader."""
        with tempfile.TemporaryDirectory(prefix='bb-yaml-contract-') as folder:
            source = Path(folder) / 'job.yaml'
            source.write_text(text)
            os.chmod(source, 0o600)
            count = subprocess.run([YQ, 'eval-all', '-o=json', '[.] | length', str(source)],
                capture_output=True, text=True, timeout=5)
            if count.returncode or count.stdout.strip() != '1':
                raise ValueError('Invalid YAML document count or syntax')
            nodes = subprocess.run([YQ, '-o=json', NODE_POLICY, str(source)],
                capture_output=True, text=True, timeout=5)
            if nodes.returncode or nodes.stdout.strip() != 'true':
                raise ValueError('Invalid YAML node policy')
            result = subprocess.run([YQ, '-o=json', '.', str(source)],
                capture_output=True, text=True, timeout=5)
            if result.returncode:
                raise ValueError('Invalid YAML')
            return json.loads(result.stdout)

    def job(self):
        return self.parse_fixture((ROOT / 'tests/fixtures/xui.yaml').read_text())

    def assert_invalid(self, job):
        self.assertTrue(list(self.validator.iter_errors(job)))

    def test_xui_example_and_shared_or_overridden_credentials(self):
        first = self.job()
        second = copy.deepcopy(first)
        second['name'] = 'xge2-xui-files'
        self.validator.validate(first)
        self.validator.validate(second)
        second['archive']['password'] = 'different synthetic password'
        second['archive']['keep'] = 10
        second['upload'] = {'type': 'dropbox', 'token': 'different synthetic token'}
        self.validator.validate(second)
        self.assertNotEqual(first['archive']['password'], second['archive']['password'])

    def test_upload_provider_shapes_and_multiple_destinations(self):
        job = self.job()
        for upload in (
            {'type': 'dropbox', 'token': 'synthetic token', 'directory': '/backups'},
            {'type': 'ftp', 'url': 'ftps://backup.example.com/files',
             'username': 'backup', 'password': 'synthetic ftp password'},
            [job['upload'], {'type': 'dropbox', 'token': 'synthetic token'}],
        ):
            with self.subTest(upload_type=type(upload).__name__):
                job['upload'] = upload
                self.validator.validate(job)
        del job['upload']
        self.validator.validate(job)

    def test_database_and_snapshot_jobs(self):
        job = self.job()
        del job['backup']
        job['database'] = {'name': 'wordpress', 'user': 'backup', 'password': 'synthetic'}
        self.validator.validate(job)
        del job['database']
        job['prepare'] = {'command': ['/usr/local/sbin/rpcn-backup', 'snapshot'],
            'source_from_stdout': True, 'cleanup_on_success': True, 'timeout_seconds': 1200}
        self.validator.validate(job)

    def test_quiet_and_obsolete_or_unknown_keys_are_rejected(self):
        for section, key in ((None, 'quiet'), ('archive', 'quiet'),
                             ('backup', 'source'), (None, 'env_file')):
            with self.subTest(section=section, key=key):
                job = self.job()
                (job if section is None else job[section])[key] = True
                self.assert_invalid(job)

    def test_encryption_is_explicit_and_never_implicitly_plaintext(self):
        job = self.job()
        del job['archive']['password']
        self.assert_invalid(job)
        job['archive']['encryption'] = 'none'
        self.validator.validate(job)
        job['archive']['password'] = 'not silently ignored'
        self.assert_invalid(job)

    def test_paths_types_credentials_and_upload_fields_are_checked(self):
        mutations = [
            lambda j: j['backup'].update(paths='/etc/x-ui'),
            lambda j: j['backup'].update(paths=['relative/path']),
            lambda j: j['archive'].update(keep=0),
            lambda j: j['archive'].update(compression=10),
            lambda j: j['archive'].update(password=''),
            lambda j: j['archive'].update(password='X' * 100),
            lambda j: j['archive'].update(password='synthetic-é-passphrase'),
            lambda j: j['archive'].update(password='line\nbreak'),
            lambda j: j['archive'].update(password='null\x00byte'),
            lambda j: j.update(upload={'type': 'dropbox', 'token': ''}),
            lambda j: j.update(upload={'type': 'ftp', 'url': 'ftp://user:pass@example.com',
                                       'username': 'u', 'password': 'p'}),
            lambda j: j.update(upload={'type': 'rclone', 'remote': 'pcloud:/'}),
        ]
        for index, mutation in enumerate(mutations):
            with self.subTest(case=index):
                job = self.job()
                mutation(job)
                self.assert_invalid(job)

    def test_yaml_rejects_duplicate_keys_aliases_tags_and_multiple_documents(self):
        for text in (
            'archive:\n  password: first\n  password: second\n',
            'defaults: &defaults\n  name: hello\ncopy: *defaults\n',
            'name: !custom ignored\n',
            'name: first\n---\nname: second\n',
            'name: [broken\n',
        ):
            with self.subTest(fixture=text.splitlines()[0]):
                with self.assertRaises(ValueError):
                    self.parse_fixture(text)

    def test_yaml_shell_metacharacters_remain_literal_data(self):
        with tempfile.TemporaryDirectory(prefix='bb-no-eval-') as folder:
            sentinel = Path(folder) / 'must-not-exist'
            password = f'$(touch {sentinel}); "quotes" $HOME [*]'
            job = self.parse_fixture('name: fixture\narchive:\n  password: ' +
                json.dumps(password) + '\nbackup:\n  paths: [/etc/x-ui]\n')
            self.validator.validate(job)
            self.assertEqual(job['archive']['password'], password)
            self.assertFalse(sentinel.exists())


class ArchiveTransportTests(unittest.TestCase):
    def setUp(self):
        if not SEVENZIP:
            raise RuntimeError('Set BASHBACKUP_7ZIP to the reviewed 7-Zip binary')
        self.temp = tempfile.TemporaryDirectory(prefix='bb-archive-contract-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        os.chmod(self.root, 0o700)
        self.payload = b'Disposable archive fixture\x00\xff\n' * 100
        (self.root / 'sample.txt').write_bytes(self.payload)
        self.password = 'Synthetic "quotes" $;[] \\ spaces ' + 'passphrase'

    def tool(self, args, password=None):
        proc = subprocess.Popen([SEVENZIP, '-sccUTF-8', *args], cwd=self.root,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            start_new_session=True)
        try:
            # The password-dependent commands block on the input pipe here.
            if password is not None:
                time.sleep(0.025)
                self.assertIsNone(proc.poll(), 'Expected a password prompt before input')
                cmdline = Path(f'/proc/{proc.pid}/cmdline').read_bytes()
                environ = Path(f'/proc/{proc.pid}/environ').read_bytes()
                parent = Path('/proc/self/cmdline').read_bytes()
                secret = password.encode()
                self.assertNotIn(secret, cmdline)
                self.assertNotIn(secret, environ)
                self.assertNotIn(secret, parent)
                self.assertNotIn(secret, b'\x00'.join(os.fsencode(a) for a in args))
            payload = b'' if password is None else (password + '\n').encode()
            out, err = proc.communicate(payload, timeout=8)
        except BaseException:
            proc.kill()
            proc.communicate()
            raise
        self.assertNotIn(self.password.encode(), out + err)
        if password:
            self.assertNotIn(password.encode(), out + err)
        return proc.returncode, out + err

    def create(self, method='AES256', password=None):
        archive = self.root / (method + '.zip')
        password = self.password if password is None else password
        rc, output = self.tool(['a', '-tzip', '-mmt=1', '-mx=5', '-mem=' + method,
            '-p', str(archive), 'sample.txt'], password)
        self.assertEqual(rc, 0, output.decode(errors='replace'))
        return archive, password

    def test_aes_zip_creation_validation_and_extraction_detached_from_tty(self):
        archive, password = self.create()
        with zipfile.ZipFile(archive) as handle:
            info = handle.getinfo('sample.txt')
            self.assertTrue(info.flag_bits & 1)
            self.assertEqual(info.compress_type, 99)  # WinZip AES marker.
            self.assertIn(b'\x01\x99', info.extra)
        for args in (['t', str(archive)], ['x', '-y', '-o' + str(self.root / 'out'), str(archive)]):
            rc, output = self.tool(args, password)
            self.assertEqual(rc, 0, output.decode(errors='replace'))
        self.assertEqual((self.root / 'out/sample.txt').read_bytes(), self.payload)

    def test_wrong_password_and_absent_input_fail_without_hanging(self):
        archive, _ = self.create()
        rc, _ = self.tool(['t', str(archive)], 'wrong synthetic password')
        self.assertNotEqual(rc, 0)
        rc, _ = self.tool(['t', str(archive)])
        self.assertNotEqual(rc, 0)

    def test_truncated_archive_is_rejected(self):
        archive, password = self.create()
        archive.write_bytes(archive.read_bytes()[:40])
        # Corrupt input can fail before prompting, so send it without waiting.
        result = subprocess.run([SEVENZIP, 't', str(archive)], cwd=self.root,
            input=(password + '\n').encode(), capture_output=True,
            start_new_session=True, timeout=8)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(password.encode(), result.stdout + result.stderr)

    def test_zipcrypto_archive_remains_readable_with_the_same_safe_input(self):
        archive, password = self.create('ZipCrypto')
        with zipfile.ZipFile(archive) as handle:
            self.assertEqual(handle.read('sample.txt', pwd=password.encode()), self.payload)
        rc, output = self.tool(['x', '-y', '-o' + str(self.root / 'legacy'), str(archive)], password)
        self.assertEqual(rc, 0, output.decode(errors='replace'))
        self.assertEqual((self.root / 'legacy/sample.txt').read_bytes(), self.payload)

    def test_backend_rejects_unicode_and_overlong_zip_passwords(self):
        for password in ("synthetic-é-passphrase", "X" * 100):
            with self.subTest(length=len(password)):
                archive = self.root / "unsupported.zip"
                rc, _ = self.tool(["a", "-tzip", "-mem=AES256", "-p",
                    str(archive), "sample.txt"], password)
                self.assertNotEqual(rc, 0)
                archive.unlink(missing_ok=True)

    def test_explicit_plain_zip_needs_no_password(self):
        archive = self.root / 'plain.zip'
        rc, output = self.tool(['a', '-tzip', str(archive), 'sample.txt'])
        self.assertEqual(rc, 0, output.decode(errors='replace'))
        with zipfile.ZipFile(archive) as handle:
            self.assertFalse(handle.getinfo('sample.txt').flag_bits & 1)
            self.assertEqual(handle.read('sample.txt'), self.payload)

    def test_supported_password_boundaries_and_spaces_round_trip(self):
        for password in (' leading and trailing spaces ', 'X' * 99):
            with self.subTest(length=len(password)):
                archive, _ = self.create(password=password)
                rc, output = self.tool(['t', str(archive)], password)
                self.assertEqual(rc, 0, output.decode(errors='replace'))
                archive.unlink()


if __name__ == '__main__':
    unittest.main(verbosity=2)
