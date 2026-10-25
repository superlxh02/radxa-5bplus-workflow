"""Host-adapter tests run entirely against temporary files and mocked systemd."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[1] / 'deploy' / 'hostctl.py'
SPEC = importlib.util.spec_from_file_location('rock_panel_hostctl', SOURCE)
hostctl = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(hostctl)


class ThermalBoostTests(unittest.TestCase):
    TOKEN = '0123456789abcdef01234567'

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.zone = self.root / 'thermal_zone'
        self.zone.mkdir()
        for name, value in {
            'policy': 'step_wise',
            'trip_point_0_temp': '50000',
            'trip_point_1_temp': '85000',
            'trip_point_2_temp': '115000',
        }.items():
            (self.zone / name).write_text(value)
        self.pending = self.root / 'pending.json'
        self.addCleanup(patch.stopall)
        patch.object(hostctl, 'zone', return_value=self.zone).start()
        patch.object(hostctl, 'PENDING', self.pending).start()
        patch.object(hostctl, 'CONFIG', self.root / 'thermal.json').start()
        patch.object(hostctl.secrets, 'token_hex', return_value=self.TOKEN).start()

    def assert_protection_intact(self):
        self.assertEqual((self.zone / 'policy').read_text(), 'step_wise')
        self.assertEqual((self.zone / 'trip_point_1_temp').read_text(), '85000')
        self.assertEqual((self.zone / 'trip_point_2_temp').read_text(), '115000')

    def test_precise_independent_timer_then_normal_rollback(self):
        def schedule(argv, **kwargs):
            # The fallback must exist before the fan threshold is lowered.
            self.assertEqual((self.zone / 'trip_point_0_temp').read_text(), '50000')
            self.assertEqual(json.loads(self.pending.read_text()),
                             {'token': self.TOKEN, 'previous': 50})
            self.assertEqual(argv[0], 'systemd-run')
            self.assertIn('--on-active=60s', argv)
            self.assertIn('--timer-property=AccuracySec=1s', argv)
            self.assertLess(argv.index('--timer-property=AccuracySec=1s'),
                            argv.index(hostctl.SELF))
            self.assertEqual(argv[-3:], [hostctl.SELF, '--rollback-thermal', self.TOKEN])
            self.assertTrue(kwargs['check'])
            self.assertTrue(kwargs['capture_output'])
            return subprocess.CompletedProcess(argv, 0)

        with patch.object(hostctl.subprocess, 'run', side_effect=schedule) as run:
            status = hostctl.thermal({'action': 'boost'})
        run.assert_called_once()
        self.assertEqual(status['startThreshold'], 40)
        self.assertTrue(status['boostPending'])
        self.assert_protection_intact()

        status = hostctl.rollback(self.TOKEN)
        self.assertEqual(status['startThreshold'], 50)
        self.assertFalse(self.pending.exists())
        self.assert_protection_intact()

    def test_timer_setup_failure_restores_threshold_and_clears_pending(self):
        with patch.object(hostctl.subprocess, 'run',
                          side_effect=subprocess.CalledProcessError(1, 'systemd-run')):
            with self.assertRaises(subprocess.CalledProcessError):
                hostctl.thermal({'action': 'boost'})
        self.assertEqual((self.zone / 'trip_point_0_temp').read_text(), '50000')
        self.assertFalse(self.pending.exists())
        self.assert_protection_intact()

    def test_threshold_write_failure_keeps_existing_restore_path(self):
        original_threshold = hostctl.threshold
        writes = []

        def write(value):
            writes.append(value)
            if value == 40:
                raise ValueError('simulated threshold failure')
            original_threshold(value)

        with patch.object(hostctl.subprocess, 'run',
                          return_value=subprocess.CompletedProcess([], 0)) as run, \
             patch.object(hostctl, 'threshold', side_effect=write):
            with self.assertRaisesRegex(ValueError, 'simulated threshold failure'):
                hostctl.thermal({'action': 'boost'})
        run.assert_called_once()
        self.assertIn('--timer-property=AccuracySec=1s', run.call_args.args[0])
        self.assertEqual(writes, [40, 50])
        self.assertEqual((self.zone / 'trip_point_0_temp').read_text(), '50000')
        self.assertFalse(self.pending.exists())
        self.assert_protection_intact()

    def test_stale_token_does_not_restore_another_boost(self):
        with patch.object(hostctl.subprocess, 'run',
                          return_value=subprocess.CompletedProcess([], 0)):
            hostctl.thermal({'action': 'boost'})
        status = hostctl.rollback('ffffffffffffffffffffffff')
        self.assertEqual(status['startThreshold'], 40)
        self.assertTrue(self.pending.exists())
        self.assert_protection_intact()


if __name__ == '__main__':
    unittest.main()
