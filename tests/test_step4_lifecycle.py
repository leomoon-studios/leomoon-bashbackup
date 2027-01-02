"""Full CLI with synthetic upload stubs and a real curl loopback HTTP fixture."""
import http.server
import json
import os
from pathlib import Path
import signal
import subprocess
import threading
import time
import unittest
import zipfile

from test_step3_archive import BuildFixture


class LifecycleTests(BuildFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.provider_secret = 'Synthetic provider "quote" \\ tab\tpassword'
        self.credential = self.jobs / 'rclone.conf'
        self.credential.write_text(self.provider_secret)
        self.credential.chmod(0o600)
        self.mode = self.root / 'mode'
        self.mode.write_text('success')
        self.report = self.root / 'report'
        self.job['notifications'] = {'email': {'from': 'backup@example.com', 'to': ['alerts@example.com']}}
        wrapper = '''#!/usr/bin/python3
import json, os, pathlib, sys, time
root = pathlib.Path(ROOT)
a = sys.argv[1:]
mode = (root / 'mode').read_text()
name = pathlib.Path(sys.argv[0]).name
report = {'tool': name, 'argv': pathlib.Path('/proc/self/cmdline').read_bytes().decode().replace('\\0',' ')}
if name == 'mail':
    report['body'] = sys.stdin.read()
else:
    p = pathlib.Path(a[a.index('--config')+1])
    assert p.stat().st_mode & 0o777 in (0o600, 0o400)
    raw = p.read_text()
    if name == 'curl':
        assert p.parent.stat().st_mode & 0o777 == 0o700
        assert a[0] == '-q'
        settings = {}
        for line in raw.splitlines():
            if ' = ' in line:
                k,v = line.split(' = ',1)
                settings.setdefault(k,[]).append(json.loads(v))
        secret = next((s.removeprefix('Authorization: Bearer ') for s in settings.get('header',[]) if s.startswith('Authorization:')), None)
        secret = secret or settings['user'][0].split(':',1)[1]
        if 'user' in settings: assert settings['user'][0].startswith('fixture:')
        assert secret == (root / 'jobs/rclone.conf').read_text()
        report['url'] = settings['url'][0]
        report['headers'] = [h for h in settings.get('header',[]) if not h.startswith('Authorization:')]
        payload = pathlib.Path(a[a.index('--upload-file')+1])
        response = pathlib.Path(a[a.index('--output')+1])
        response.write_text(json.dumps({'id':'id:fixture', 'size': payload.stat().st_size if mode != 'wrong-size' else 0}))
    else:
        secret = raw
        assert a[0] == 'copyto' and a[-1].startswith('fixture:/')
        assert not any(k.startswith('RCLONE_') for k in os.environ)
    assert secret not in report['argv']
    assert secret not in '\\0'.join(os.environ.values())
with (root / 'report').open('a') as out: out.write(json.dumps(report)+'\\n')
if name == 'mail': sys.exit(1 if mode == 'mail-fail' else 0)
if mode == 'sleep':
    (root/'started').touch()
    time.sleep(60)
if mode in ('fail', 'mail-fail'):
    print(secret, file=sys.stderr)
    sys.exit(7)
if name == 'curl':
    print('401' if mode == 'http-fail' else '200', end='')
'''.replace('ROOT', repr(str(self.root)))
        for name in ('curl', 'rclone', 'mail'):
            path = self.bin / name
            path.write_text(wrapper)
            path.chmod(0o755)

    def provider(self, kind):
        if kind == 'dropbox':
            return {'type': kind, 'token': self.provider_secret, 'directory': '/backups/é "quoted"'}
        if kind == 'ftp':
            return {'type': kind, 'url': 'ftp://127.0.0.1/backups', 'username': 'fixture', 'password': self.provider_secret}
        return {'type': kind, 'path': str(self.bin / 'rclone'), 'config': str(self.credential), 'remote': 'fixture:/backups'}

    def config(self):
        config = self.jobs / 'job.yaml'
        config.write_text(json.dumps(self.job))
        config.chmod(0o600)
        return config

    def run_job(self, quiet=False):
        result = subprocess.run([str(self.script), '--config', str(self.config()), *(['-q'] if quiet else [])],
            capture_output=True, text=True, env=self.env, timeout=20, cwd='/')
        for secret in (self.secret, self.provider_secret):
            self.assertNotIn(secret, result.stdout + result.stderr)
        self.assertEqual(list(self.work.iterdir()), [])
        self.assertEqual(list(self.out.glob('.bashbackup.*')), [])
        return result

    def reports(self):
        return [json.loads(line) for line in self.report.read_text().splitlines()] if self.report.exists() else []

    def prepare(self, extra='', cleanup=True):
        self.snapshot = self.root / 'rpcn-snapshot.tar'
        self.snapshot.write_bytes(b'RPCN database and score snapshot')
        self.snapshot.chmod(0o600)
        helper = self.bin / 'prepare'
        helper.write_text('#!/bin/bash\n' + extra + '\nprintf "%s\\n" ' + repr(str(self.snapshot)) + '\n')
        helper.chmod(0o755)
        self.job['prepare'] = {'command': [str(helper)], 'source_from_stdout': True,
            'cleanup_on_success': cleanup, 'timeout_seconds': 1}

    def test_all_providers_succeed_before_retention(self):
        for kind in ('dropbox', 'ftp', 'rclone'):
            with self.subTest(kind=kind):
                self.job['upload'] = self.provider(kind)
                self.previous()
                self.env['RCLONE_CONFIG_FIXTURE_TOKEN'] = 'ignored override'
                result = self.run_job()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('completed successfully', result.stdout)
                self.assertEqual(len(list(self.out.glob('*.zip'))), 2)
        self.assertFalse(any(r['tool'] == 'mail' for r in self.reports()))

    def test_transport_failures_preserve_local_and_old_archives_and_alert_even_quiet(self):
        old = self.previous()
        self.prepare()
        for kind in ('dropbox', 'ftp', 'rclone'):
            with self.subTest(kind=kind):
                self.mode.write_text('fail')
                self.job['upload'] = self.provider(kind)
                result = self.run_job(quiet=True)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, '')
                self.assertEqual(result.stderr, '')
                self.assertTrue(all(path.exists() for path in old))
                self.assertTrue(self.snapshot.exists())
        self.assertEqual(len([r for r in self.reports() if r['tool'] == 'mail']), 3)
        for report in self.reports():
            self.assertNotIn(self.provider_secret, json.dumps(report))

    def test_http_status_and_dropbox_metadata_are_checked(self):
        old = self.previous()
        self.job['upload'] = self.provider('dropbox')
        for mode in ('http-fail', 'wrong-size'):
            self.mode.write_text(mode)
            self.assertEqual(self.run_job().returncode, 1)
            self.assertTrue(all(p.exists() for p in old))

    def test_multiple_destinations_failure_prevents_retention(self):
        old = self.previous()
        self.job['upload'] = [self.provider('rclone'), self.provider('dropbox')]
        self.mode.write_text('wrong-size')
        self.assertEqual(self.run_job().returncode, 1)
        self.assertEqual([r['tool'] for r in self.reports()], ['rclone', 'curl', 'mail'])
        self.assertTrue(all(p.exists() for p in old))

    def test_prepared_snapshot_is_archived_and_removed_only_after_success(self):
        del self.job['backup']
        self.prepare()
        expected = self.snapshot.read_bytes()
        result = self.run_job(quiet=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assertFalse(self.snapshot.exists())
        target = self.extract(next(self.out.glob('*.zip')))
        self.assertEqual((target / str(self.snapshot).lstrip('/')).read_bytes(), expected)

    def test_prepared_cleanup_can_be_disabled(self):
        self.prepare(cleanup=False)
        self.assertEqual(self.run_job().returncode, 0)
        self.assertTrue(self.snapshot.exists())

    def test_preparer_failure_timeout_or_extra_output_cannot_publish(self):
        old = self.previous()
        for extra in ('exit 9', 'sleep 3', 'printf "extra\\n"'):
            with self.subTest(extra=extra):
                self.prepare(extra)
                result = self.run_job()
                self.assertEqual(result.returncode, 1)
                self.assertIn('during preparation', result.stderr)
                self.assertEqual(len(list(self.out.glob('*.zip'))), len(old))
                self.assertTrue(self.snapshot.exists())

    def test_unprotected_rclone_config_fails_without_upload(self):
        self.job['upload'] = self.provider('rclone')
        self.credential.chmod(0o644)
        self.assertEqual(self.run_job().returncode, 1)
        self.assertEqual([r['tool'] for r in self.reports()], ['mail'])

    def test_rclone_job_uses_private_binary_without_executable_override(self):
        self.job['upload'] = self.provider('rclone')
        del self.job['upload']['path']
        result = self.run_job()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([r['tool'] for r in self.reports()], ['rclone'])

    def test_mail_failure_does_not_mask_backup_failure(self):
        self.job['upload'] = self.provider('ftp')
        self.mode.write_text('mail-fail')
        result = self.run_job()
        self.assertEqual(result.returncode, 1)
        self.assertIn('notification could not be delivered', result.stderr)

    def test_interrupted_upload_cleans_workspace_and_keeps_snapshot_and_archives(self):
        old = self.previous()
        self.prepare()
        self.job['upload'] = self.provider('dropbox')
        self.mode.write_text('sleep')
        process = subprocess.Popen([str(self.script), '--config', str(self.config())],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.env, start_new_session=True)
        try:
            for _ in range(200):
                if (self.root / 'started').exists(): break
                if process.poll() is not None: break
                time.sleep(.025)
            self.assertTrue((self.root / 'started').exists())
            process.send_signal(signal.SIGTERM)
            out, err = process.communicate(timeout=8)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        self.assertNotEqual(process.returncode, 0)
        self.assertNotIn(self.provider_secret, out + err)
        self.assertEqual(list(self.work.iterdir()), [])
        self.assertTrue(self.snapshot.exists())
        self.assertTrue(all(p.exists() for p in old))

    def test_real_curl_config_roundtrip_with_local_http(self):
        received = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(handler):
                body = handler.rfile.read(int(handler.headers['Content-Length']))
                received.append((dict(handler.headers), body))
                payload = json.dumps({'id': 'id:fixture', 'size': len(body)}).encode()
                handler.send_response(200)
                handler.send_header('Content-Length', str(len(payload)))
                handler.end_headers()
                handler.wfile.write(payload)
            def log_message(*args): pass
        server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        # Test-only endpoint substitution; production has a fixed HTTPS Dropbox URL.
        wrapper = self.bin / 'curl'
        wrapper.write_text('''#!/usr/bin/python3
import os, pathlib, sys
args = sys.argv[1:]
p = pathlib.Path(args[args.index('--config')+1])
s = p.read_text().replace('https://content.dropboxapi.com/2/files/upload', ENDPOINT)
p.write_text(s)
args[args.index('--proto')+1] = '=http'
os.execv('/usr/bin/curl', ['curl', *args])
'''.replace('ENDPOINT', repr(f'http://127.0.0.1:{server.server_port}/upload')))
        # Tabs are legal in FTP passwords but not HTTP Authorization headers.
        self.provider_secret = 'Synthetic token "quoted" \\ literal'
        self.job['upload'] = self.provider('dropbox')
        result = self.run_job()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(received), 1)
        headers, body = received[0]
        self.assertEqual(headers['Authorization'], 'Bearer ' + self.provider_secret)
        api = json.loads(headers['Dropbox-API-Arg'])
        self.assertTrue(api['path'].startswith('/backups/é "quoted"/fixture_'))
        self.assertTrue(body.startswith(b'PK'))


    def test_excluded_prepared_snapshot_is_retained_and_fails(self):
        self.prepare()
        self.job['backup']['exclude'].append('*rpcn-snapshot*')
        self.assertEqual(self.run_job().returncode, 1)
        self.assertTrue(self.snapshot.exists())
        self.assertEqual(list(self.out.glob('*.zip')), [])

    def test_real_ftp_upload_preserves_credential_escaping(self):
        self.provider_secret = 'Synthetic FTP "quoted" \\ password'
        import socket
        import socketserver
        observed = []
        class Handler(socketserver.StreamRequestHandler):
            def handle(handler):
                listener = None
                handler.wfile.write(b'220 Local test FTP\r\n')
                while True:
                    line = handler.rfile.readline()
                    if not line: break
                    command, _, argument = line.rstrip(b'\r\n').partition(b' ')
                    if command == b'USER': reply = b'331 Password required'
                    elif command == b'PASS':
                        observed.append(('password', argument.decode()))
                        reply = b'230 Logged in'
                    elif command == b'PWD': reply = b'257 "/"'
                    elif command in (b'CWD', b'MKD'): reply = b'250 Directory ready'
                    elif command == b'TYPE': reply = b'200 Type set'
                    elif command == b'EPSV':
                        listener = socket.socket()
                        listener.settimeout(5)
                        listener.bind(('127.0.0.1', 0))
                        listener.listen(1)
                        reply = f'229 Entering Extended Passive Mode (|||{listener.getsockname()[1]}|)'.encode()
                    elif command == b'STOR':
                        handler.wfile.write(b'150 Send data\r\n')
                        connection, _ = listener.accept()
                        with connection:
                            payload = bytearray()
                            while chunk := connection.recv(65536): payload.extend(chunk)
                        listener.close()
                        observed.append(('payload', bytes(payload)))
                        reply = b'226 Transfer complete'
                    elif command == b'QUIT':
                        handler.wfile.write(b'221 Bye\r\n')
                        break
                    else: reply = b'200 OK'
                    handler.wfile.write(reply + b'\r\n')
        server = socketserver.TCPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        (self.bin / 'curl').unlink()
        (self.bin / 'curl').symlink_to('/usr/bin/curl')
        self.job['upload'] = self.provider('ftp')
        self.job['upload']['url'] = f'ftp://127.0.0.1:{server.server_address[1]}/backups'
        result = self.run_job()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(observed[0], ('password', self.provider_secret))
        self.assertTrue(observed[1][1].startswith(b'PK'))

    def test_interrupted_destination_validation_removes_pending_copy(self):
        from test_step3_archive import SEVENZIP
        old = self.previous()
        (self.bin / '7zz').unlink()
        (self.bin / '7zz').write_text('''#!/usr/bin/python3
import os, pathlib, sys, time
if sys.argv[1] == 't' and '.bashbackup.' in sys.argv[-1]:
    pathlib.Path(MARKER).touch()
    time.sleep(60)
os.execv(ARCHIVER, [ARCHIVER, *sys.argv[1:]])
'''.replace('MARKER', repr(str(self.root / 'started'))).replace('ARCHIVER', repr(SEVENZIP)))
        (self.bin / '7zz').chmod(0o755)
        process = subprocess.Popen([str(self.script), '--config', str(self.config())],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.env, start_new_session=True)
        try:
            for _ in range(200):
                if (self.root / 'started').exists() or process.poll() is not None: break
                time.sleep(.025)
            self.assertTrue((self.root / 'started').exists())
            self.assertEqual(len(list(self.out.glob('.bashbackup.*'))), 1)
            process.send_signal(signal.SIGTERM)
            _, err = process.communicate(timeout=8)
            self.assertEqual(process.returncode, 143, err)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate()
        self.assertEqual(list(self.work.iterdir()), [])
        self.assertEqual(list(self.out.glob('.bashbackup.*')), [])
        self.assertTrue(all(p.exists() for p in old))


    def test_quiet_archive_failure_still_sends_email(self):
        self.job['backup']['paths'] = [str(self.root / 'missing-source')]
        result = self.run_job(quiet=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout + result.stderr, '')
        mail = [r for r in self.reports() if r['tool'] == 'mail']
        self.assertEqual(len(mail), 1)
        self.assertIn('failed during archive', mail[0]['body'])

    def test_quiet_mail_failure_remains_silent_and_keeps_failure_status(self):
        self.job['upload'] = self.provider('ftp')
        self.mode.write_text('mail-fail')
        result = self.run_job(quiet=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout + result.stderr, '')
        self.assertEqual(len([r for r in self.reports() if r['tool'] == 'mail']), 1)


    def test_quiet_interruption_keeps_signal_status_and_sends_email(self):
        self.mode.write_text('sleep')
        self.job['upload'] = self.provider('rclone')
        process = subprocess.Popen([str(self.script), '--config', str(self.config()), '-q'],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.env, start_new_session=True)
        try:
            for _ in range(200):
                if (self.root / 'started').exists() or process.poll() is not None:
                    break
                time.sleep(.025)
            self.assertTrue((self.root / 'started').exists())
            process.send_signal(signal.SIGTERM)
            out, err = process.communicate(timeout=8)
            self.assertEqual(process.returncode, 143)
            self.assertEqual(out + err, '')
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate()
        self.assertEqual(list(self.work.iterdir()), [])
        mail = [r for r in self.reports() if r['tool'] == 'mail']
        self.assertEqual(len(mail), 1)
        self.assertIn('failed during interruption', mail[0]['body'])


if __name__ == '__main__':
    unittest.main()
