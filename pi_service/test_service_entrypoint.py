"""Deployment gate: nfc_service.py must be a non-empty, runnable service.

An empty or entry-point-less file compiles, imports and exits 0, which makes
systemd report "Deactivated successfully" in a restart loop. These tests fail
for that case instead of relying on syntax validation.
"""
import ast
import http.client
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SERVICE = Path(__file__).resolve().with_name('nfc_service.py')
PORT = 5001


def _is_main_guard(node: ast.AST) -> bool:
    if not isinstance(node, ast.If) or not isinstance(node.test, ast.Compare):
        return False
    t = node.test
    names = [getattr(t.left, 'id', None)] + [getattr(c, 'value', None) for c in t.comparators]
    calls_main = any(
        isinstance(s, ast.Expr) and isinstance(s.value, ast.Call)
        and getattr(s.value.func, 'id', None) == 'main'
        for s in node.body
    )
    return '__name__' in names and '__main__' in names and calls_main


class ServiceEntryPointTests(unittest.TestCase):
    def test_source_is_not_empty_and_has_entry_point(self):
        data = SERVICE.read_bytes()
        self.assertGreater(len(data), 50_000, 'nfc_service.py is empty or truncated')
        tree = ast.parse(data.decode('utf-8'))
        mains = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'main']
        self.assertEqual(len(mains), 1, 'nfc_service.py must define exactly one main()')
        self.assertTrue(any(_is_main_guard(n) for n in tree.body),
                        "nfc_service.py must end with `if __name__ == '__main__': main()`")

    def test_process_stays_running_and_serves_api(self):
        with socket.socket() as probe:
            if probe.connect_ex(('127.0.0.1', PORT)) == 0:
                self.skipTest(f'port {PORT} already in use')
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ,
                       TAPTRACK_NFC_MODE='mock',
                       TAPTRACK_MOTOR_MODE='mock',
                       TAPTRACK_NFC_DB_PATH=os.path.join(tmp, 'events.sqlite3'),
                       TAPTRACK_MOTOR_ACTUATION_ENABLED='false',
                       TAPTRACK_MOTOR_STATE_PATH=os.path.join(tmp, 'motor-state.json'))
            proc = subprocess.Popen([sys.executable, str(SERVICE)], cwd=str(SERVICE.parent),
                                    env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 15
                listening = False
                while time.monotonic() < deadline and proc.poll() is None:
                    with socket.socket() as s:
                        if s.connect_ex(('127.0.0.1', PORT)) == 0:
                            listening = True
                            break
                    time.sleep(0.2)
                self.assertIsNone(proc.poll(), 'service exited immediately (exit %s)' % proc.poll())
                self.assertTrue(listening, 'service never opened port 5001')
                time.sleep(1)
                self.assertIsNone(proc.poll(), 'service did not stay running')
                conn = http.client.HTTPConnection('127.0.0.1', PORT, timeout=3)
                conn.request('GET', '/api/scans')
                self.assertLess(conn.getresponse().status, 500)
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


if __name__ == '__main__':
    unittest.main()
