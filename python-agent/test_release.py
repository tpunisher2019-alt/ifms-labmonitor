import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import update_worker as worker


class ReleaseTests(unittest.TestCase):
    def test_upgrade_and_rollback(self):
        folder = Path(__file__).resolve().parents[1] / 'outputs'
        for platform in ('windows', 'linux'):
            for failure in (False, True):
                with self.subTest(platform=platform, failure=failure), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    stage = root / 'data/updates/test'
                    stage.mkdir(parents=True)
                    for v, dest in [('1.0.0', root), ('1.0.1', stage)]:
                        package = folder / f'IFMS-LabMonitor-Python-{platform}-{v}.zip'
                        with zipfile.ZipFile(package) as z:
                            self.assertIsNone(z.testzip())
                            self.assertIn('install.bat' if platform=='windows' else 'install.sh',z.namelist())
                            self.assertTrue(json.loads(z.read('config.json'))['enabled'])
                            self.assertTrue(any(n.startswith('wheels/psutil') for n in z.namelist()))
                            if platform=='linux':
                                self.assertNotIn(b'\r',z.read('install-linux.sh'))
                            self.assertEqual(json.loads(z.read('manifest.json'))['platform'],platform)
                            for f in json.loads(z.read('manifest.json'))['files']:
                                self.assertEqual(f['sha256'],hashlib.sha256(z.read(f['path'])).hexdigest())
                                (dest/f['path']).write_bytes(z.read(f['path']))
                    def service(action):
                        if action=='start' and not failure:
                            (root/'data/running-version').write_text('1.0.1')
                    with patch.object(worker,'control',side_effect=service), patch('time.sleep'),patch('win32serviceutil.QueryServiceStatus',return_value=(0,4)):
                        worker.apply(dict(root=str(root),stage=str(stage),version='1.0.1',jobId='test'))
                    result=json.loads(next((root/'data').glob('update-result-*.json')).read_text())
                    self.assertEqual(result['status'],'failed' if failure else 'succeeded')
                    self.assertIn("VERSION = '1.0.0'" if failure else "VERSION = '1.0.1'",(root/'agent.py').read_text(encoding='utf-8'))
