"""Explicit mocked test suite; never discovers the live serial diagnostic."""
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path


def forbid_serial(*args, **kwargs):
    raise AssertionError('Real serial access is prohibited during automated tests.')


if __name__ == '__main__':
    os.environ.pop('TAPTRACK_MOTOR_STATE_PATH', None)
    with tempfile.TemporaryDirectory(prefix='taptrack-test-state-') as test_state:
        os.environ['TAPTRACK_NFC_DB_PATH'] = str(Path(test_state) / 'nfc-events.sqlite3')
        sys.modules['serial'] = types.SimpleNamespace(Serial=forbid_serial)
        suite = unittest.defaultTestLoader.loadTestsFromNames([
            'test_motor_controller', 'test_motor_recovery', 'test_nfc_service',
            'test_password_reset_service', 'test_motor_identity', 'test_motor_connection', 'test_service_entrypoint',
        ])
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        sys.exit(not result.wasSuccessful())
