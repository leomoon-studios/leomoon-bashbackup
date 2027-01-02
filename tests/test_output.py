"""CLI output modes with real encrypted archives and excluded input files."""
import json
import subprocess
import unittest

from test_step3_archive import BuildFixture


class OutputTests(BuildFixture, unittest.TestCase):
    def run_job(self, *flags):
        config = self.jobs / 'job.yaml'
        config.write_text(json.dumps(self.job))
        config.chmod(0o600)
        result = subprocess.run([str(self.script), '--config', str(config), *flags],
            capture_output=True, text=True, env=self.env, timeout=20, cwd='/')
        self.assertNotIn(self.secret, result.stdout + result.stderr)
        self.assertEqual(list(self.work.iterdir()), [])
        return result

    def test_default_shows_stages_without_file_paths(self):
        result = self.run_job()
        self.assertEqual(result.returncode, 0, result.stderr)
        for stage in ('Preparing backup.', 'Collecting backup files.', 'Creating archive.',
                      'Validating archive.', 'Saving validated archive.',
                      'Uploading backups (if configured).', 'Applying local retention.',
                      'job completed successfully.'):
            self.assertIn('BashBackup: ' + stage, result.stdout)
        self.assertNotIn('Including:', result.stdout)
        self.assertNotIn(str(self.data), result.stdout)
        self.assertEqual(result.stderr, '')

    def test_short_and_long_verbose_list_only_included_paths(self):
        for flag in ('-v', '--verbose'):
            with self.subTest(flag=flag):
                result = self.run_job(flag)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('Including: ' + str(self.data / 'keep\\ file.txt'), result.stdout)
                self.assertIn('Creating archive.', result.stdout)
                self.assertNotIn('omit.skip', result.stdout)
                self.assertNotIn('Thumbs.db', result.stdout)
                self.assertNotIn(self.payload.decode(errors='replace'), result.stdout)
                self.assertEqual(result.stderr, '')

    def test_quiet_wins_in_either_flag_order(self):
        for flags in (('-q',), ('--quiet',), ('-q', '-v'), ('-v', '-q'),
                      ('--quiet', '--verbose'), ('--verbose', '--quiet')):
            with self.subTest(flags=flags):
                result = self.run_job(*flags)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, '')
                self.assertEqual(result.stderr, '')

    def test_quiet_verbose_failure_is_silent_with_failure_exit_status(self):
        self.job['backup']['paths'] = [str(self.root / 'missing')]
        result = self.run_job('-v', '-q')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, '')
        self.assertEqual(result.stderr, '')
        self.assertFalse(list(self.out.glob('*.zip')))

    def test_verbose_escapes_terminal_control_characters(self):
        path = self.data / 'escape\x1b[31m.txt'
        path.write_text('private file contents')
        result = self.run_job('--verbose')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('\x1b', result.stdout)
        self.assertIn('escape\\E[31m.txt', result.stdout)
        self.assertNotIn('private file contents', result.stdout)

    def test_verbose_does_not_forward_raw_archiver_output(self):
        import shlex
        from test_step3_archive import SEVENZIP
        archiver = self.bin / '7zz'
        archiver.unlink()
        archiver.write_text('#!/bin/bash\nprintf "RAW_ARCHIVER_OUTPUT\\n"\n'
                            'printf "RAW_ARCHIVER_ERROR\\n" >&2\nexec ' + shlex.quote(SEVENZIP) + ' "$@"\n')
        archiver.chmod(0o755)
        result = self.run_job('-v')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Including:', result.stdout)
        self.assertNotIn('RAW_ARCHIVER', result.stdout + result.stderr)

    def test_verbose_lists_database_dump_without_dump_contents(self):
        dumper = self.bin / 'mariadb-dump'
        dumper.write_text('#!/bin/bash\nif [[ $1 == --no-defaults ]]; then echo MariaDB; exit 0; fi\n'
                          'printf "PRIVATE_SQL_CONTENTS\\n"\n')
        dumper.chmod(0o755)
        self.job['database'] = {'name': 'fixture', 'user': 'backup', 'password': self.database_secret}
        result = self.run_job('--verbose')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Including: database/fixture.sql', result.stdout)
        self.assertNotIn('PRIVATE_SQL_CONTENTS', result.stdout + result.stderr)
        self.assertNotIn(self.database_secret, result.stdout + result.stderr)

    def test_verbose_lists_prepared_snapshot_without_helper_diagnostics(self):
        import shlex
        snapshot = self.root / 'snapshot.tar'
        snapshot.write_bytes(b'PRIVATE_SNAPSHOT_CONTENTS')
        snapshot.chmod(0o600)
        helper = self.bin / 'prepare'
        helper.write_text('#!/bin/bash\nprintf "PRIVATE_HELPER_DIAGNOSTICS\\n" >&2\n'
                          'printf "%s\\n" ' + shlex.quote(str(snapshot)) + '\n')
        helper.chmod(0o755)
        self.job['prepare'] = {'command': [str(helper)], 'source_from_stdout': True}
        result = self.run_job('-v')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Including: ' + str(snapshot), result.stdout)
        self.assertNotIn('PRIVATE_SNAPSHOT_CONTENTS', result.stdout + result.stderr)
        self.assertNotIn('PRIVATE_HELPER_DIAGNOSTICS', result.stdout + result.stderr)
        self.assertFalse(snapshot.exists())


    def test_quiet_invalid_arguments_are_silent_in_either_order(self):
        for args in (('--invalid', '-q'), ('-q', '--invalid'), ('--invalid', '--quiet'),
                     ('--quiet', '--invalid'), ('--config', '-q'), ('-q',), ('--quiet',)):
            with self.subTest(args=args):
                result = subprocess.run([str(self.script), *args], capture_output=True,
                    text=True, env=self.env, timeout=10)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout + result.stderr, '')

    def test_quiet_configuration_failures_are_silent(self):
        for mode in ('invalid-yaml', 'permissions', 'missing'):
            with self.subTest(mode=mode):
                config = self.jobs / 'bad.yaml'
                config.write_text('name: [broken' if mode == 'invalid-yaml' else json.dumps(self.job))
                config.chmod(0o644 if mode == 'permissions' else 0o600)
                if mode == 'missing':
                    config.unlink()
                result = subprocess.run([str(self.script), '--config', str(config), '--quiet'],
                    capture_output=True, text=True, env=self.env, timeout=10)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout + result.stderr, '')
                self.assertEqual(list(self.work.iterdir()), [])

    def test_quiet_help_and_version_are_silent_in_either_order(self):
        for info in ('--help', '--version'):
            for args in ((info, '-q'), ('--quiet', info)):
                with self.subTest(args=args):
                    result = subprocess.run([str(self.script), *args], capture_output=True,
                        text=True, env=self.env, timeout=10)
                    self.assertEqual(result.returncode, 0)
                    self.assertEqual(result.stdout + result.stderr, '')

    def test_sourced_quiet_run_preserves_status_and_caller_output(self):
        config = self.jobs / 'missing.yaml'
        result = subprocess.run(['bash', '-c',
            'source "$1"; bb_main --config "$2" -q; status=$?; '
            'printf "caller-output:%s\\n" "$status"; printf "caller-error\\n" >&2',
            '_', str(self.script), str(config)], capture_output=True,
            text=True, env=self.env, timeout=10)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, 'caller-output:2\n')
        self.assertEqual(result.stderr, 'caller-error\n')
