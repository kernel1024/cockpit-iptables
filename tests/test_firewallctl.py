import json
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import firewallctl as fw


class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.script = root / 'firewall.sh'
        self.marker = root / 'loaded'
        self.old = f'#!/bin/bash\nset -e\nprintf old > {self.marker}\n'.encode()
        self.new = f'#!/bin/bash\nset -e\nprintf new > {self.marker}\n'.encode()
        self.script.write_bytes(self.old)
        for k, v in [('SCRIPT', self.script), ('STATE', root / 'state'), ('WINDOW', 0.25), ('SCRIPT_TIMEOUT', 0.4)]:
            p = patch.object(fw, k, v)
            p.start(); self.addCleanup(p.stop)
        self.txid = 'a' * 32

    def enqueue(self, content=None, revision=None):
        real_run = subprocess.run
        def fake_run(args, **kw):
            if args[0] == 'systemctl': return subprocess.CompletedProcess(args, 0)
            return real_run(args, **kw)
        with patch.object(fw, 'service_state', return_value='inactive'), patch.object(fw.subprocess, 'run', side_effect=fake_run):
            return fw.enqueue({'id': self.txid, 'script': (content or self.new).decode(), 'revision': revision or fw.digest(self.old)})

    def state(self):
        with fw.locked(): return fw.snapshot()

    def create(self, content=None, revision=None):
        with patch.object(fw, 'service_state', return_value='inactive'):
            return fw.create({'script': (self.old if content is None else content).decode(),
                              'revision': revision})

    def test_first_run_creates_without_execution(self):
        self.script.unlink()
        self.assertIsNone(self.state()['revision'])
        result = self.create()
        self.assertEqual(result['revision'], fw.digest(self.old))
        self.assertEqual(result['script'], self.old.decode())
        self.assertEqual(self.script.read_bytes(), self.old)
        self.assertEqual(self.script.stat().st_mode & 0o777, 0o700)
        self.assertFalse(self.marker.exists())
        self.enqueue(); fw.worker()
        self.assertEqual(self.state()['phase'], 'rolled_back')
        self.assertEqual(self.marker.read_text(), 'old')

    def test_create_refuses_existing_script(self):
        with self.assertRaisesRegex(ValueError, 'already exists'):
            self.create(self.new)
        self.assertEqual(self.script.read_bytes(), self.old)

    def test_create_rejects_bad_syntax(self):
        self.script.unlink()
        with self.assertRaisesRegex(ValueError, 'syntax'):
            self.create(b'if then\n')
        self.assertFalse(self.script.exists())

    def test_create_rejects_stale_revision(self):
        self.script.unlink()
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.create(revision='wrong')
        self.assertFalse(self.script.exists())

    def test_apply_requires_initial_script(self):
        self.script.unlink()
        with self.assertRaisesRegex(ValueError, 'Create a known-good'):
            self.enqueue()
        self.assertFalse(self.script.exists())

    def test_create_rejects_pending_transaction(self):
        self.enqueue()
        self.script.unlink()
        with self.assertRaisesRegex(ValueError, 'pending'):
            self.create()
        self.assertFalse(self.script.exists())

    def test_expiry_runs_old_script(self):
        self.enqueue(); fw.worker()
        self.assertEqual(self.state()['phase'], 'rolled_back')
        self.assertEqual(self.script.read_bytes(), self.old)
        self.assertEqual(self.marker.read_text(), 'old')

    def test_confirm_keeps_new_script(self):
        self.enqueue()
        t = threading.Thread(target=fw.worker); t.start()
        self.addCleanup(t.join)
        until = time.monotonic() + 2
        while self.state()['phase'] != 'awaiting' and time.monotonic() < until: time.sleep(.005)
        fw.confirm(self.txid); t.join()
        self.assertEqual(self.state()['phase'], 'confirmed')
        self.assertEqual(self.script.read_bytes(), self.new)
        self.assertEqual(self.marker.read_text(), 'new')

    def test_bad_syntax(self):
        with self.assertRaisesRegex(ValueError, 'syntax'):
            self.enqueue(b'if then\n')
        self.assertEqual(self.script.read_bytes(), self.old)

    def test_failed_apply_reverts(self):
        self.enqueue(self.new + b'exit 7\n'); fw.worker()
        self.assertEqual(self.state()['phase'], 'rolled_back')
        self.assertEqual(self.marker.read_text(), 'old')

    def test_hung_script_reverts(self):
        self.enqueue(self.new + b'sleep 10\n'); fw.worker()
        self.assertEqual(self.state()['phase'], 'rolled_back')
        self.assertEqual(self.marker.read_text(), 'old')

    def test_reject_stale(self):
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.enqueue(revision='wrong')

    def test_reject_second_transaction(self):
        self.enqueue()
        with self.assertRaisesRegex(ValueError, 'pending'):
            self.enqueue()

    def test_service_recovery(self):
        self.enqueue()
        with fw.locked():
            fw.save(fw.read_state(), 'applying')
            fw.atomic(self.script, self.new)
        fw.recover()
        self.assertEqual(self.state()['phase'], 'rolled_back')
        self.assertEqual(self.marker.read_text(), 'old')

    def test_late_confirm(self):
        self.enqueue()
        with fw.locked():
            fw.save(fw.read_state(), 'awaiting', deadline=time.monotonic() - 1)
        with self.assertRaisesRegex(ValueError, 'expired'):
            fw.confirm(self.txid)

    def test_failed_rollback_visible(self):
        self.old = b'exit 9\n'; self.script.write_bytes(self.old)
        self.enqueue(self.new + b'exit 7\n'); fw.worker()
        self.assertEqual(self.state()['phase'], 'rollback_failed')
        self.assertEqual(self.script.read_bytes(), self.old)


if __name__ == '__main__': unittest.main()
