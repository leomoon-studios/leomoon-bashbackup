"""Reproduce CI's owned read-only Go module cache without network downloads."""
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
COLLECTOR=Path(os.environ.get('BASHBACKUP_NOTICE_COLLECTOR',ROOT/'scripts/collect-go-notices.sh'))


class NoticeCleanupTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(tempfile.mkdtemp(prefix='bb-notice-cleanup-'))
        self.addCleanup(self.cleanup)
        for name in ('bin','work','goroot','binaries'):
            (self.root/name).mkdir(mode=0o700)
        (self.root/'goroot/LICENSE').write_text('Synthetic runtime license')
        self.shared=self.root/'shared-cache'
        self.env=dict(os.environ,PATH=str(self.root/'bin')+':'+os.environ['PATH'],
            TMPDIR=str(self.root/'work'),BB_FAKE_GOROOT=str(self.root/'goroot'))
        self.env.pop('GOMODCACHE',None)
        (self.root/'bin/go').write_text('''#!/bin/bash
set -eu
case "$1 $2" in
    'version -m')
        printf 'fixture: go1.27.5\\n\\tdep\\texample.com/fixture\\tv1.2.3\\th1:synthetic\\n'
        ;;
    'mod download')
        directory=$GOMODCACHE/example.com/fixture@v1.2.3
        mkdir -p "$directory"
        printf 'Synthetic module license' > "$directory/LICENSE"
        chmod 0444 "$directory/LICENSE"
        chmod 0555 "$directory"
        if [[ ${BB_FAKE_FAIL:-false} == true ]]; then exit 7; fi
        printf '{"Dir":"%s","Sum":"h1:synthetic"}\\n' "$directory"
        ;;
    'env GOROOT') printf '%s\\n' "$BB_FAKE_GOROOT" ;;
    *) exit 9 ;;
esac
''')
        (self.root/'bin/go').chmod(0o755)

    def cleanup(self):
        for directory,_,_ in os.walk(self.root):
            os.chmod(directory,0o700)
        shutil.rmtree(self.root)

    def run_collector(self,env=None):
        return subprocess.run([str(COLLECTOR),str(self.root/'binaries'),str(self.root/'notices')],
            env=env or self.env,capture_output=True,text=True,timeout=10)

    def test_owned_readonly_cache_is_removed_after_success(self):
        result=self.run_collector()
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(list((self.root/'work').iterdir()),[])
        self.assertEqual((self.root/'notices/go-modules/example.com/fixture@v1.2.3/LICENSE').read_text(),
            'Synthetic module license')

    def test_original_failure_status_survives_readonly_cache_cleanup(self):
        result=self.run_collector(dict(self.env,BB_FAKE_FAIL='true'))
        self.assertEqual(result.returncode,7,result.stderr)
        self.assertEqual(list((self.root/'work').iterdir()),[])
        self.assertNotIn('Permission denied',result.stderr)

    def test_external_cache_remains_untouched_by_cleanup(self):
        result=self.run_collector(dict(self.env,GOMODCACHE=str(self.shared)))
        self.assertEqual(result.returncode,0,result.stderr)
        module=self.shared/'example.com/fixture@v1.2.3'
        self.assertTrue((module/'LICENSE').is_file())
        self.assertEqual(stat.S_IMODE(module.stat().st_mode),0o555)
        self.assertEqual(list((self.root/'work').iterdir()),[])


if __name__=='__main__': unittest.main()
