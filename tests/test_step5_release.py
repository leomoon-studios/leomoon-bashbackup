"""Verify real architecture-specific release bundles and offline installation."""
import hashlib
import json
import lzma
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest

import jsonschema
from test_step3_archive import ROOT, YQ, SEVENZIP

TOOLS = ('yq', 'jq', '7zz', 'rclone', 'xz')
SOURCE_FILES = {'README.md', 'LICENSE', 'CHANGELOG.md', 'install.sh', 'schema/job.schema.json',
    'scripts/install-tools.sh', 'examples/files.yaml', 'examples/database.yaml',
    'examples/rclone.yaml', 'examples/dropbox.yaml', 'examples/ftp.yaml'}
BUILD_FILES = {'scripts/package-release.sh', '.github/workflows/release.yml'}


class ReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = Path(os.environ.get('BASHBACKUP_BUNDLE', ''))
        if not (cls.bundle / 'TOOLS.sha256').is_file():
            raise RuntimeError('Set BASHBACKUP_BUNDLE to a prepared, verified tools bundle')
        cls.arch = (cls.bundle / 'ARCHITECTURE').read_text().strip()
        cls.package_name = f'bashbackup-4.0.2-linux-{cls.arch}'

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='bb-release-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.checkout = self.root / 'checkout'
        for file in SOURCE_FILES | BUILD_FILES | {'src/bb'}:
            target = self.checkout / file
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / file, target)
        self.output = self.root / 'output'
        self.env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', SOURCE_DATE_EPOCH='0')
        self.artifact = self.output / (self.package_name + '.tar.gz')

    def package(self, tag='v4.0.2', env=None):
        return subprocess.run([str(self.checkout / 'scripts/package-release.sh'), tag,
            str(self.output), self.arch, str(self.bundle)], capture_output=True,
            text=True, env=env or self.env, timeout=40)

    def unpack(self):
        result = self.package()
        self.assertEqual(result.returncode, 0, result.stderr)
        target = self.root / 'unpacked'
        target.mkdir(mode=0o700)
        with tarfile.open(self.artifact) as archive:
            self.assertEqual(archive.getmember(self.package_name+'/examples').mode, 0o700)
            archive.extractall(target, filter='data')
        # Python's data filter intentionally drops directory modes. Restore the
        # checked private example mode before testing actual loader permissions.
        (target/self.package_name/'examples').chmod(0o700)
        return target / self.package_name

    def run_installer(self, package, destination, env=None):
        return subprocess.run([str(package / 'install.sh'), str(destination)],
            capture_output=True, text=True, env=env or self.env, timeout=10)

    def test_version_help_and_generic_cron(self):
        result = subprocess.run([str(self.checkout / 'src/bb'), '--version'], capture_output=True, text=True)
        self.assertEqual(result.stdout, 'BashBackup 4.0.2\n')
        help_text = subprocess.check_output([str(self.checkout / 'src/bb'), '--help'], text=True)
        for snippet in ('--config', 'website.yaml -q', '--verbose', '-v,', 'yq v4.55.1', '0600/0400'):
            self.assertIn(snippet, help_text)

    def test_allowlist_permissions_checksums_and_notice_coverage(self):
        secret = 'SYNTHETIC_DO_NOT_PACKAGE'
        for name in ('.env','private.key','jobs/private.yaml','STEPS_LOCAL.md'):
            path=self.checkout/name
            path.parent.mkdir(exist_ok=True)
            path.write_text(secret)
        package = self.unpack()
        expected = SOURCE_FILES | {'bb','ARCHITECTURE','DEPENDENCIES.md','SHA256SUMS'} | {'bin/'+t for t in TOOLS}
        expected |= {'licenses/'+str(p.relative_to(self.bundle/'licenses')) for p in (self.bundle/'licenses').rglob('*') if p.is_file()}
        actual = {str(p.relative_to(package)) for p in package.rglob('*') if p.is_file()}
        self.assertEqual(actual, expected)
        for name in actual:
            path = package/name
            if name.startswith('bin/') or name in ('bb','install.sh','scripts/install-tools.sh'):
                self.assertEqual(path.stat().st_mode & 0o777, 0o755)
            if name.startswith('examples/'):
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn(secret.encode(), path.read_bytes())
        self.assertEqual((package/'examples').stat().st_mode & 0o777, 0o700)
        verified=subprocess.run(['sha256sum','--check','--status','SHA256SUMS'],cwd=package)
        self.assertEqual(verified.returncode,0)
        self.assertTrue((package/'licenses/GO-MODULES.tsv').is_file())
        self.assertGreater(len(list((package/'licenses/go-modules').rglob('*LICENSE*'))),10)

    def test_reproducible_artifact_and_portable_checksum(self):
        self.assertEqual(self.package().returncode,0)
        before=hashlib.sha256(self.artifact.read_bytes()).hexdigest()
        check=subprocess.run(['sha256sum','--check',self.artifact.name+'.sha256'],cwd=self.output,capture_output=True)
        self.assertEqual(check.returncode,0)
        self.assertEqual(self.package(tag='4.0.2').returncode,0)
        self.assertEqual(hashlib.sha256(self.artifact.read_bytes()).hexdigest(),before)
        self.assertEqual(list(self.output.glob('.package.*')),[])

    def test_bad_tag_and_source_symlink_are_refused(self):
        for tag in ('v3.1.1','v4.0.2-extra','../v4.0.2'):
            self.assertNotEqual(self.package(tag).returncode,0)
        readme=self.checkout/'README.md'
        readme.unlink()
        readme.symlink_to(ROOT/'README.md')
        self.assertNotEqual(self.package().returncode,0)
        self.assertEqual(list(self.output.iterdir()),[])

    def test_bad_epoch_preserves_previous_artifact(self):
        self.assertEqual(self.package().returncode,0)
        digest=hashlib.sha256(self.artifact.read_bytes()).hexdigest()
        self.assertNotEqual(self.package(env=dict(self.env,SOURCE_DATE_EPOCH='invalid')).returncode,0)
        self.assertEqual(hashlib.sha256(self.artifact.read_bytes()).hexdigest(),digest)
        self.assertEqual(list(self.output.glob('.package.*')),[])

    def test_offline_install_preserves_existing_jobs_and_backups(self):
        package=self.unpack()
        destination=self.root/'installed'
        for directory in ('jobs','backups'):
            (destination/directory).mkdir(parents=True)
            (destination/directory/'keep').write_text('existing private data')
        fakebin=self.root/'fakebin'
        fakebin.mkdir()
        marker=self.root/'network-used'
        for tool in ('curl','wget','xz','unzip'):
            path=fakebin/tool
            path.write_text('#!/bin/bash\ntouch '+str(marker)+'\nexit 99\n')
            path.chmod(0o755)
        result=self.run_installer(package,destination,dict(self.env,PATH=str(fakebin)+':'+os.environ['PATH']))
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertFalse(marker.exists())
        for directory in ('jobs','backups'):
            self.assertEqual((destination/directory/'keep').read_text(),'existing private data')
            self.assertEqual((destination/directory).stat().st_mode & 0o777,0o700)
        for tool in TOOLS:
            self.assertEqual((destination/'bin'/tool).read_bytes(),(package/'bin'/tool).read_bytes())
        self.assertTrue((destination/'licenses/Go-LICENSE').is_file())
        # Installing a second time must retain jobs/backups too.
        self.assertEqual(self.run_installer(package,destination).returncode,0)

    def test_tampered_bundle_fails_before_destination_changes(self):
        package=self.unpack()
        (package/'bin/yq').write_text('tampered')
        destination=self.root/'installed'
        result=self.run_installer(package,destination)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('checksum',result.stderr.lower())
        self.assertFalse(destination.exists())

    def test_wrong_host_architecture_and_missing_tool_fail_before_install(self):
        package=self.unpack()
        fakebin=self.root/'fakebin'
        fakebin.mkdir()
        wrong='aarch64' if self.arch=='amd64' else 'x86_64'
        (fakebin/'uname').write_text('#!/bin/bash\nprintf '+wrong+'\\n\n')
        (fakebin/'uname').chmod(0o755)
        destination=self.root/'installed'
        result=self.run_installer(package,destination,dict(self.env,PATH=str(fakebin)+':'+os.environ['PATH']))
        self.assertNotEqual(result.returncode,0)
        self.assertIn('architecture',result.stderr)
        self.assertFalse(destination.exists())
        (package/'bin/jq').unlink()
        self.assertNotEqual(self.run_installer(package,destination).returncode,0)
        self.assertFalse(destination.exists())

    def test_all_examples_and_readme_links_match_package(self):
        package=self.unpack()
        schema=json.loads((package/'schema/job.schema.json').read_text())
        for source in (package/'examples').glob('*.yaml'):
            job=json.loads(subprocess.check_output([YQ,'-o=json','.',str(source)],text=True))
            jsonschema.Draft202012Validator(schema).validate(job)
            result=subprocess.run(['bash','-c','source "$1"; bb_load_job "$2"','_',str(package/'bb'),str(source)],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
        text=(package/'README.md').read_text()
        self.assertNotIn('ansible',text.lower())
        for target in re.findall(r'\]\(([^)]+)\)',text):
            if '://' not in target and not target.startswith('#'):
                self.assertTrue((package/target).is_file(),target)

    def test_installed_cli_encrypted_roundtrip_and_old_backup_readability(self):
        package=self.unpack()
        destination=self.root/'installed'
        self.assertEqual(self.run_installer(package,destination).returncode,0)
        source=self.root/'source.txt'
        source.write_bytes(b'Offline installed backup\x00\xff')
        archive_dir=destination/'backups'
        password='synthetic private password'
        old=archive_dir/'website_20000101-000000.zip'
        created=subprocess.run([SEVENZIP,'a','-tzip','-mem=ZipCrypto','-p',str(old),source.name],cwd=self.root,
            input=password+'\n',capture_output=True,text=True,timeout=8)
        self.assertEqual(created.returncode,0,created.stderr)
        old_digest=hashlib.sha256(old.read_bytes()).hexdigest()
        credential=destination/'jobs/rclone.conf'
        credential.write_text('[fixture]\ntype = local\n')
        credential.chmod(0o600)
        remote=self.root/'delivered'
        job={'name':'website','backup':{'paths':[str(source)]},
            'archive':{'directory':str(archive_dir),'password':password},
            'upload':{'type':'rclone','remote':'fixture:'+str(remote),'config':str(credential)}}
        config=destination/'jobs/job.yaml'
        config.write_text(json.dumps(job));config.chmod(0o600)
        result=subprocess.run([str(destination/'bb'),'--config',str(config),'-q'],capture_output=True,text=True,cwd='/',timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout,'')
        self.assertEqual(hashlib.sha256(old.read_bytes()).hexdigest(),old_digest)
        archives=list(archive_dir.glob('*.zip'))
        self.assertEqual(len(archives),2)
        delivered=list(remote.glob('*.zip'));self.assertEqual(len(delivered),1)
        self.assertEqual(delivered[0].read_bytes(),next(p for p in archives if p!=old).read_bytes())
        for archive in archives:
            extract=self.root/archive.stem
            result=subprocess.run([str(destination/'bin/7zz'),'x','-y','-o'+str(extract),str(archive)],
                input=password+'\n',capture_output=True,text=True,timeout=8)
            self.assertEqual(result.returncode,0,result.stderr)
            expected=extract/source.name if archive==old else extract/str(source).lstrip('/')
            self.assertEqual(expected.read_bytes(),source.read_bytes())

    def test_private_xz_without_system_commands(self):
        executable=self.bundle/'bin/xz'
        source=self.root/'data.xz';source.write_bytes(lzma.compress(b'pinned xz fixture'))
        fakebin=self.root/'empty-bin';fakebin.mkdir()
        result=subprocess.run([str(executable),'-dc',str(source)],env=dict(self.env,PATH=str(fakebin)),capture_output=True,timeout=5)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout,b'pinned xz fixture')

    def test_workflow_gates_both_architectures_before_publication(self):
        workflow=json.loads(subprocess.check_output([YQ,'-o=json','.',str(self.checkout/'.github/workflows/release.yml')],text=True))
        job=workflow['jobs']['test-and-package']
        self.assertEqual({i['arch'] for i in job['strategy']['matrix']['include']},{'amd64','arm64'})
        self.assertEqual(workflow['jobs']['release']['needs'],'test-and-package')
        self.assertEqual(workflow['jobs']['release']['if'],"startsWith(github.ref, 'refs/tags/')")
        steps=job['steps']
        test_index=next(i for i,s in enumerate(steps) if 'unittest discover' in s.get('run',''))
        pack_index=next(i for i,s in enumerate(steps) if s['name'].startswith('Package reviewed'))
        self.assertLess(test_index,pack_index)
        self.assertEqual(steps[test_index]['env']['BASHBACKUP_MARIADB_BASE'],'/usr')


if __name__=='__main__': unittest.main()
