"""Real CLI dependency preflight with an isolated PATH and synthetic jobs."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from test_step3_archive import SOURCE, YQ, SEVENZIP


class StartupDependencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='bb-startup-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir(mode=0o700)
        self.jobs = self.root / 'jobs'
        self.jobs.mkdir(mode=0o700)
        self.work = self.root / 'work'
        self.work.mkdir(mode=0o700)
        self.script = self.root / 'bb'
        shutil.copyfile(SOURCE, self.script)
        self.script.chmod(0o755)
        self.marker = self.root / 'preparation-ran'
        helper = self.root / 'prepare'
        helper.write_text('#!/bin/bash\nprintf "unexpected preparation" > ' + repr(str(self.marker)) + '\n')
        helper.chmod(0o755)
        self.secret = 'Synthetic startup archive password'
        self.config = self.jobs / 'job.yaml'
        self.config.write_text(json.dumps({'name': 'startup-fixture',
            'archive': {'password': self.secret, 'directory': str(self.root / 'archives')},
            'prepare': {'command': [str(helper)], 'source_from_stdout': True}}))
        self.config.chmod(0o600)
        self.env = dict(os.environ, PATH=str(self.bin), TMPDIR=str(self.work), PYTHONDONTWRITEBYTECODE='1')
        self.tools = {'yq': YQ, 'jq': shutil.which('jq'), 'timeout': shutil.which('timeout'),
            'curl': shutil.which('curl'), '7zz': SEVENZIP}

    def populate(self, omit=(), archiver='7zz'):
        for name, executable in self.tools.items():
            if name not in omit:
                (self.bin / (archiver if name == '7zz' else name)).symlink_to(executable)

    def run_cli(self, *args):
        result = subprocess.run([str(self.script), *map(str, args)], capture_output=True,
            text=True, env=self.env, timeout=5)
        self.assertNotIn(self.secret, result.stdout + result.stderr)
        self.assertFalse(self.marker.exists())
        self.assertFalse((self.root / 'archives').exists())
        self.assertEqual(list(self.work.iterdir()), [])
        return result

    def test_each_missing_tool_fails_before_configuration_or_preparation(self):
        for name in self.tools:
            with self.subTest(tool=name):
                self.populate(omit=(name,))
                # No filesystem/parser tools are in PATH: this must run before loading.
                result = self.run_cli('--config', self.config, '-q')
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assertEqual(result.stderr, '')
                result = self.run_cli('--config', self.config)
                self.assertEqual(result.returncode, 2)
                expected = 'bin/7zz or bin/7z' if name == '7zz' else ('bin/' + name if name in ('yq', 'jq') else name)
                self.assertEqual(result.stderr, f'BashBackup: Missing required tools: {expected}.\n')
                for path in self.bin.iterdir(): path.unlink()

    def test_all_missing_tools_are_listed_in_one_error(self):
        result = self.run_cli('--config', self.config)
        self.assertEqual(result.returncode, 2)
        self.assertIn('Missing required tools:', result.stderr)
        for tool in ('bin/yq', 'bin/jq', 'timeout', 'curl', 'bin/7zz or bin/7z'):
            self.assertIn(tool, result.stderr)
        self.assertEqual(result.stderr.count('\n'), 1)

    def test_either_archiver_name_satisfies_preflight(self):
        for archiver in ('7zz', '7z'):
            with self.subTest(archiver=archiver):
                self.populate(archiver=archiver)
                result = subprocess.run(['/bin/bash', '-c', 'source "$1"; bb_check_dependencies', '_', str(self.script)],
                    env=self.env, capture_output=True, text=True, timeout=3)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout + result.stderr, '')
                for path in self.bin.iterdir(): path.unlink()

    def test_help_and_version_skip_dependency_preflight(self):
        # Help uses cat, but none of the five preflight dependencies are available.
        (self.bin / 'cat').symlink_to(shutil.which('cat'))
        for flag in ('--help', '--version'):
            with self.subTest(flag=flag):
                result = self.run_cli(flag)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn('Missing required tools', result.stderr)


    def test_system_tools_cannot_satisfy_missing_private_dependencies(self):
        self.populate()
        system = self.root / 'system-bin'
        system.mkdir()
        for tool in ('yq', 'jq', '7zz'):
            (system / tool).symlink_to(self.bin / tool)
        # Leave valid system binaries available, but remove the private copies.
        for tool in ('yq', 'jq', '7zz'):
            (system / tool).unlink()
            (system / tool).symlink_to(self.tools[tool])
            (self.bin / tool).unlink()
        self.env['PATH'] = str(system) + ':' + str(self.bin)
        result = self.run_cli('--config', self.config)
        self.assertEqual(result.returncode, 2)
        self.assertIn('bin/yq, bin/jq, bin/7zz or bin/7z', result.stderr)

    def test_private_tools_override_system_only_inside_backup_process(self):
        self.populate()
        system = self.root / 'system-bin'
        system.mkdir()
        for tool in ('yq', 'jq', '7zz'):
            path = system / tool
            path.write_text('#!/bin/bash\nprintf "wrong system tool"\n')
            path.chmod(0o755)
        env = dict(self.env, PATH=str(system)+':'+str(self.bin))
        harness = 'before=$PATH; source "$1"; bb_check_dependencies || exit $?; command -v yq; command -v jq; command -v 7zz'
        result = subprocess.run(['/bin/bash', '-c', harness, '_', str(self.script)],
            env=env, capture_output=True, text=True, timeout=3)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), [str(self.bin / tool) for tool in ('yq','jq','7zz')])
        self.assertEqual(env['PATH'], str(system)+':'+str(self.bin))

if __name__ == '__main__':
    unittest.main()
