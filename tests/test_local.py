import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from rma import local


class LocalTests(unittest.TestCase):
    def test_rejects_bad_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'settings.json'
            for value in ({'page_limit': -1}, {'page_limit': True}, {'delay_seconds': 0}, {'delay_seconds': float('nan')}, {'refresh_inventory': 'false'}):
                path.write_text(json.dumps(value))
                with self.assertRaises(ValueError):
                    local.settings(path)

    def test_inventory_failure_stops_before_browser(self):
        with patch('rma.local.settings', return_value=(100, 3, True)), patch('rma.local.command', return_value=1) as cmd, patch('rma.local.status_page') as status:
            self.assertEqual(local.main(), 2)
            cmd.assert_called_once_with('rma.sitemaps', '--entities-only')
            self.assertIn('Inventory refresh failed', status.call_args.args[0])

    def test_blocked_page_is_not_success(self):
        with tempfile.TemporaryDirectory() as tmp, patch('rma.local.ROOT', Path(tmp)), patch('rma.local.settings', return_value=(100, 3, False)), patch('rma.local.command', return_value=3) as cmd, patch('rma.local.status_page') as status:
            self.assertEqual(local.main(), 3)
            self.assertEqual(cmd.call_count, 1)
            self.assertIn('--headed', cmd.call_args.args)
            self.assertIn('refused', status.call_args.args[0])

    def test_success_opens_only_current_report(self):
        with tempfile.TemporaryDirectory() as tmp, patch('rma.local.ROOT', Path(tmp)), patch('rma.local.settings', return_value=(100, 3, False)), patch('rma.local.webbrowser.open') as opened:
            root = Path(tmp)
            def run(module, *args):
                if module == 'rma.profiles':
                    snapshot = args[-1]
                    raw = root / 'data' / '_bulk' / ('profiles-' + snapshot)
                    raw.mkdir(parents=True)
                    (raw / 'shard-00.jsonl.gz').touch()
                if module == 'rma.analyse':
                    report = root / 'data' / 'analysis' / args[-1] / 'report.html'
                    report.parent.mkdir(parents=True)
                    report.write_text('fixture')
                return 0
            with patch('rma.local.command', side_effect=run):
                self.assertEqual(local.main(), 0)
            self.assertIn('/data/analysis/local-', opened.call_args.args[0])
