"""Static source-copy checks only; never execute PHP or contact a database."""
import hashlib
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


class BackendSnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = json.loads((ROOT / 'BACKEND_SOURCE.json').read_text())

    def test_exact_source_file_inventory(self):
        self.assertEqual(set(self.manifest['files']), {
            'php/api.php', 'php/bootstrap.php', 'php/gift-code.php', 'php/migrate.php',
        })
        self.assertEqual(set(p.name for p in (ROOT / 'php').iterdir()), {
            'api.php', 'bootstrap.php', 'gift-code.php', 'migrate.php', 'config.example.php',
        })
        self.assertRegex(self.manifest['source_release'], r'^[0-9a-f]{40}$')

    def test_source_file_hashes_and_sizes(self):
        for name, metadata in self.manifest['files'].items():
            with self.subTest(path=name):
                path = ROOT / name
                self.assertFalse(path.is_symlink())
                raw = path.read_bytes()
                self.assertEqual(len(raw), metadata['bytes'])
                self.assertEqual(hashlib.sha256(raw).hexdigest(), metadata['sha256'])

    def test_required_literal_include_dependencies_present(self):
        for name in self.manifest['files']:
            text = (ROOT / name).read_text()
            for dependency in re.findall(
                r"(?:require|include)(?:_once)?\s+__DIR__\s*\.\s*['\"](/[^'\"]+)['\"]", text
            ):
                with self.subTest(path=name, dependency=dependency):
                    self.assertTrue((ROOT / 'php' / dependency.lstrip('/')).is_file())

    def test_progress_actions_present_in_api_and_frontend(self):
        api = (ROOT / 'php/api.php').read_text()
        html = (ROOT / 'index.html').read_text()
        for action in ('progress_load', 'progress_save', 'progress_reset'):
            with self.subTest(action=action):
                self.assertRegex(api, r"\$action\s*===\s*['\"]" + action + r"['\"]")
                self.assertIn(action, html)

    def test_live_config_excluded_and_template_has_empty_credentials(self):
        self.assertFalse((ROOT / 'php/config.local.php').exists())
        self.assertIn('php/config.local.php', (ROOT / '.gitignore').read_text().splitlines())
        self.assertIn('php/config.local.php', self.manifest['excluded'])
        template = (ROOT / 'php/config.example.php').read_text()
        for key in ('dsn', 'user', 'password'):
            self.assertRegex(template, r"'" + key + r"'\s*=>\s*''")


if __name__ == '__main__':
    unittest.main()
