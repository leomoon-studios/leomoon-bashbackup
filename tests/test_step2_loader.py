"""Exercise the real Bash loader with synthetic private jobs, never host backups."""
import copy
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

import jsonschema

ROOT = Path(os.environ.get('BASHBACKUP_CHECKOUT', Path(__file__).resolve().parents[1]))
SOURCE = Path(os.environ.get('BASHBACKUP_SOURCE', ROOT / 'src/bb'))
YQ = os.environ.get('BASHBACKUP_YQ', shutil.which('yq') or '')
SEVENZIP = os.environ.get('BASHBACKUP_7ZIP', shutil.which('7zz') or shutil.which('7z') or '')


class LoaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not YQ:
            raise RuntimeError('Set BASHBACKUP_YQ to the reviewed parser')
        cls.validator = jsonschema.Draft202012Validator(json.loads((ROOT / 'schema/job.schema.json').read_text()))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='bb-loader-tests-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / 'bin'
        self.jobs = self.root / 'jobs'
        self.work = self.root / 'work'
        for directory in (self.bin, self.jobs, self.work):
            directory.mkdir(mode=0o700)
        self.script = self.root / 'bb'
        shutil.copyfile(SOURCE, self.script)
        self.script.chmod(0o755)
        (self.bin / 'yq').symlink_to(YQ)
        (self.bin / 'jq').symlink_to(shutil.which('jq'))
        if SEVENZIP:
            (self.bin / '7zz').symlink_to(SEVENZIP)
        self.secret = 'Synthetic "quote" $;[] \\ secret for loader'
        self.job = {'name': 'fixture', 'backup': {'paths': ['/etc/x-ui'], 'exclude': ['*.tmp']},
            'archive': {'password': self.secret}}
        self.env = dict(os.environ, PATH=str(self.bin) + ':' + os.environ['PATH'],
            TMPDIR=str(self.work), PYTHONDONTWRITEBYTECODE='1')

    def config(self, job=None, text=None, name='job.yaml'):
        path = self.jobs / name
        path.write_text(text if text is not None else json.dumps(self.job if job is None else job))
        path.chmod(0o600)
        return path

    def run_cli(self, args, trace=False, env=None):
        command = ['bash', '-x', str(self.script)] if trace else [str(self.script)]
        result = subprocess.run(command + list(map(str, args)), capture_output=True,
            text=True, env=env or self.env, cwd='/', timeout=12)
        self.assertNotIn(self.secret, result.stdout + result.stderr)
        self.assertEqual(list(self.work.iterdir()), [], 'Private workspace leaked')
        return result

    def load(self, path, success=True):
        # Canonical JSON stays in a test-private file, not stdout or a command argument.
        output = self.root / 'loaded.json'
        harness = 'source "$1"; bb_load_job "$2" || exit $?; cp -- "$BB_JOB_FILE" "$3"'
        result = subprocess.run(['bash', '-c', harness, '_', str(self.script), str(path), str(output)],
            capture_output=True, text=True, env=self.env, cwd='/', timeout=12)
        self.assertNotIn(self.secret, result.stdout + result.stderr)
        self.assertEqual(list(self.work.iterdir()), [], 'Private workspace leaked')
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(output.read_text())
        self.assertNotEqual(result.returncode, 0)
        return result

    def test_complete_job_and_defaults_from_other_working_directory(self):
        loaded = self.load(self.config())
        self.assertEqual(loaded['archive'], {'password': self.secret, 'directory': '/bashbackup/backups',
            'keep': 7, 'compression': 5, 'encryption': 'aes256'})
        self.assertEqual(loaded['upload'], [])
        self.assertEqual(loaded['backup']['exclude'], ['*.tmp'])

    def test_rclone_defaults_to_private_binary_and_preserves_override(self):
        job = copy.deepcopy(self.job)
        job['upload'] = {'type': 'rclone', 'remote': 'fixture:/backups', 'config': '/private/rclone.conf'}
        self.assertEqual(self.load(self.config(job))['upload'][0]['path'], str(self.bin / 'rclone'))
        job['upload']['path'] = '/existing/rclone'
        self.assertEqual(self.load(self.config(job))['upload'][0]['path'], '/existing/rclone')

    def test_config_only_and_quiet_execute_and_report_missing_sources(self):
        path = self.config()
        for args in ([path], [path, '-q'], [path, '--quiet']):
            result = self.run_cli(['--config', *args])
            self.assertEqual(result.returncode, 1)
            if len(args) == 1:
                self.assertIn('Job failed during archive', result.stderr)
                self.assertIn("Collecting backup files.", result.stdout)
                self.assertNotIn("Including:", result.stdout)
            else:
                self.assertEqual(result.stdout + result.stderr, "")
        marker = self.root / 'quiet'
        harness = 'source "$1"; bb_main --config "$2" -q; code=$?; printf "%s" "$BB_QUIET" > "$3"; exit "$code"'
        result = subprocess.run(['bash', '-c', harness, '_', str(self.script), str(path), str(marker)],
            capture_output=True, text=True, env=self.env, timeout=12)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(marker.read_text(), 'true')

    def test_help_version_and_no_implicit_dotenv(self):
        marker = self.root / 'dotenv-ran'
        (self.root / '.env').write_text('touch ' + str(marker) + '\n')
        for flag in ('--help', '--version'):
            result = self.run_cli([flag])
            self.assertEqual(result.returncode, 0)
            self.assertIn('BashBackup' if flag == '--version' else '--config', result.stdout)
        self.load(self.config())
        self.assertFalse(marker.exists())
        no_parser = dict(self.env, PATH='/bin:/usr/bin')
        self.assertEqual(self.run_cli(['--help'], env=no_parser).returncode, 0)

    def test_old_flags_unknown_flags_and_missing_config_are_redacted(self):
        for args in ([], ['--config'], ['--config', '-q'], ['-p', self.secret],
                     ['--database-pass', self.secret], ['--unknown', self.secret],
                     ['--config', self.config(), '--config', self.config()]):
            with self.subTest(argument_count=len(args)):
                self.assertEqual(self.run_cli(args).returncode, 2)

    def test_distinct_jobs_and_special_characters_remain_separate_data(self):
        original = self.load(self.config(name='first.yaml'))
        override = copy.deepcopy(self.job)
        override['archive']['password'] = 'different "password" $HOME; $(false)'
        override['archive']['keep'] = 10
        override['upload'] = {'type': 'dropbox', 'token': 'other synthetic token'}
        loaded = self.load(self.config(override, name='second.yaml'))
        self.assertEqual(original['archive']['password'], self.secret)
        self.assertEqual(loaded['archive']['password'], override['archive']['password'])
        self.assertEqual(loaded['archive']['keep'], 10)
        self.assertEqual(loaded['upload'][0]['directory'], '/')

    def test_validation_matches_schema_for_supported_and_invalid_shapes(self):
        jobs = []
        for target in (
            {'type': 'rclone', 'remote': 'pcloud:/', 'config': '/etc/rclone.conf'},
            {'type': 'dropbox', 'token': 'synthetic'},
            {'type': 'ftp', 'url': 'ftps://server.example.com/files', 'username': 'backup', 'password': 'synthetic'},
            {'type': 'ftp', 'url': 'ftp://bad host.example.com', 'username': 'backup', 'password': 'synthetic'},
        ):
            job = copy.deepcopy(self.job)
            job['upload'] = target
            jobs.append(job)
        database = copy.deepcopy(self.job)
        database['database'] = {'name': 'db', 'user': 'user', 'password': 'DB password'}
        database['notifications'] = {'email': {'from': 'backup@example.com', 'to': ['alerts@example.com']}}
        jobs.append(database)
        prepared = copy.deepcopy(self.job)
        del prepared['backup']
        prepared['prepare'] = {'command': ['/usr/local/sbin/rpcn-backup', 'snapshot'], 'source_from_stdout': True}
        jobs.append(prepared)
        for mutation in (
            lambda j: j.update(quiet=True),
            lambda j: j['archive'].update(quiet=True),
            lambda j: j['archive'].update(password=''),
            lambda j: j['archive'].update(password='X' * 100),
            lambda j: j['archive'].update(password='synthetic-é'),
            lambda j: j['archive'].update(keep='7'),
            lambda j: j['archive'].update(compression=10),
            lambda j: j['backup'].update(paths='/etc/x-ui'),
            lambda j: j['backup'].update(paths=['/etc/x-ui', '/etc/x-ui']),
            lambda j: j.update(upload=[{'type': 'dropbox', 'token': ''}]),
            lambda j: j['archive'].update(encryption='none'),
        ):
            job = copy.deepcopy(self.job)
            mutation(job)
            jobs.append(job)
        plaintext = copy.deepcopy(self.job)
        plaintext['archive'] = {'encryption': 'none'}
        jobs.append(plaintext)
        for index, job in enumerate(jobs):
            with self.subTest(case=index):
                valid = self.validator.is_valid(job)
                loaded = self.load(self.config(job), success=valid)
                if valid:
                    self.assertEqual(loaded['name'], job['name'])

    def test_yaml_bad_syntax_duplicate_keys_aliases_tags_and_multidoc_are_redacted(self):
        for text in (
            'archive: ["' + self.secret + '\n',
            'name: first\nname: second\n',
            'name: &value test\ncopy: *value\n',
            'name: !custom ' + self.secret + '\n',
            'name: first\n---\nname: second\n',
        ):
            with self.subTest(kind=text.split(':')[0]):
                self.load(self.config(text=text), success=False)

    def test_file_directory_permissions_symlinks_missing_empty_and_size(self):
        path = self.config()
        for mode in (0o644, 0o666, 0o700):
            path.chmod(mode)
            self.load(path, success=False)
        path.chmod(0o400)
        self.load(path)
        self.jobs.chmod(0o755)
        self.load(path, success=False)
        self.jobs.chmod(0o700)
        symlink = self.jobs / 'link.yaml'
        symlink.symlink_to(path)
        self.load(symlink, success=False)
        self.load(self.jobs / 'missing.yaml', success=False)
        path.chmod(0o600)
        self.load(self.config(text=''), success=False)
        self.load(self.config(text='x' * (1048576 + 1)), success=False)
        self.load(self.jobs, success=False)

    def test_inherited_tracing_does_not_print_loaded_secrets(self):
        result = self.run_cli(['--config', self.config()], trace=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('set +x', result.stderr)
        self.assertNotIn('password', result.stderr)

    def test_runtime_dependencies_and_parser_stderr_are_redacted(self):
        parser = self.bin / 'yq'
        parser.unlink()
        parser.write_text('#!/bin/bash\nprintf "wrong parser version\\n"\n')
        parser.chmod(0o755)
        self.assertEqual(self.run_cli(['--config', self.config()]).returncode, 2)
        parser.write_text('''#!/bin/bash
if [[ $1 == --version ]]; then
    printf 'yq (https://github.com/mikefarah/yq/) version v4.55.1\\n'
else
    cat -- "${@: -1}" >&2
    exit 2
fi
''')
        self.assertEqual(self.run_cli(['--config', self.config()]).returncode, 2)

    def test_inherited_password_is_not_used_as_a_missing_yaml_fallback(self):
        del self.job['archive']['password']
        env = dict(self.env, bb_zip_password=self.secret)
        result = self.run_cli(['--config', self.config()], env=env)
        self.assertEqual(result.returncode, 2)
        self.assertNotIn('Job validated', result.stderr)

    def test_parser_timeout_cleans_private_workspace(self):
        parser = self.bin / 'yq'
        parser.unlink()
        parser.write_text('''#!/bin/bash
if [[ $1 == --version ]]; then
    printf 'yq (https://github.com/mikefarah/yq/) version v4.55.1\\n'
else
    exec /bin/sleep 30
fi
''')
        parser.chmod(0o755)
        started = time.monotonic()
        result = self.run_cli(['--config', self.config()])
        self.assertEqual(result.returncode, 2)
        self.assertLess(time.monotonic() - started, 9)

    def test_private_workspace_and_termination_cleanup(self):
        path = self.config()
        harness = 'source "$1"; bb_load_job "$2" || exit $?; printf "%s" "$BB_JOB_FILE"; read -r _'
        proc = subprocess.Popen(['bash', '-c', harness, '_', str(self.script), str(path)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=self.env)
        try:
            deadline = time.monotonic() + 5
            workspaces = []
            while time.monotonic() < deadline:
                workspaces = list(self.work.glob('bashbackup.*/job.json'))
                if workspaces and workspaces[0].stat().st_size:
                    break
                time.sleep(0.01)
            self.assertEqual(len(workspaces), 1)
            canonical = workspaces[0]
            self.assertEqual(canonical.stat().st_mode & 0o777, 0o600)
            self.assertEqual(canonical.parent.stat().st_mode & 0o777, 0o700)
            self.assertNotIn(self.secret.encode(), Path(f'/proc/{proc.pid}/cmdline').read_bytes())
            self.assertNotIn(self.secret.encode(), Path(f'/proc/{proc.pid}/environ').read_bytes())
            proc.send_signal(signal.SIGTERM)
            out, err = proc.communicate(timeout=5)
            self.assertEqual(proc.returncode, 143)
            self.assertNotIn(self.secret, out + err)
            self.assertEqual(list(self.work.iterdir()), [])
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()


if __name__ == '__main__':
    unittest.main(verbosity=2)
