"""Verify a clean download and ensure launchers contain no runtime data."""
import base64
import io
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile
import engine
import server
from defaults import initialize_data


class DistributionTests(unittest.TestCase):
    def test_empty_first_run_and_existing_settings_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            data=Path(tmp)/'data'
            initialize_data(data)
            self.assertEqual(sorted(p.name for p in data.iterdir()),
                             ['account.json','catalog.json','funds.json','market.json'])
            original=(data/'account.json').read_bytes()
            with patch.object(engine,'DATA',data),patch.object(server,'DATA',data):
                d=engine.dashboard()
                self.assertEqual(d['items'],[])
                self.assertEqual(d['mv'],0)
                self.assertEqual(d['cash'],100000)
                self.assertIsNone(d['indices'][0]['price'])
                with patch.object(server.models,'current',return_value={'enabled':False}):
                    self.assertIn('更新指数',server.analyze(dict(page='market',question='行情'))['answer'])
                with patch.object(server,'download_daily',side_effect=OSError('offline')):
                    self.assertEqual(server.index_histories(True),{})
                with self.assertRaisesRegex(ValueError,'更新数据'):
                    server.period_history('sh000300',[],'10y')
            (data/'llm.local.json').write_text('{"key":"test-only-canary"}')
            initialize_data(data)
            self.assertEqual((data/'account.json').read_bytes(),original)
            self.assertEqual(json.loads((data/'llm.local.json').read_text())['key'],'test-only-canary')

    def test_launcher_never_bundles_runtime_files(self):
        root=Path(__file__).resolve().parent
        modules=runpy.run_path(str(root/'build_launcher.py'))['MODULES']
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)
            for name in [*modules,'build_launcher.py']:
                shutil.copy2(root/name,target/name)
            shutil.copytree(root/'static',target/'static')
            # Building the archive needs a path, not a real desktop executable.
            (target/'desktop-window').write_bytes(b'test-only-binary')
            (target/'data').mkdir()
            for name in ['account.json','llm.local.json','sh600000.csv','overview.json']:
                (target/'data'/name).write_text('PRIVATE-DATA-CANARY')
            subprocess.run([sys.executable,str(target/'build_launcher.py'),'--build-only'],
                           check=True,capture_output=True)
            script=(target/'砚台研究台.app/Contents/MacOS/StockLab').read_text()
            payload=re.search(r'payload = b"""(.*?)"""',script,re.S).group(1)
            with ZipFile(io.BytesIO(base64.b64decode(payload))) as archive:
                self.assertFalse(any(name.startswith('data/') for name in archive.namelist()))
                self.assertIn('defaults.py',archive.namelist())
                self.assertFalse(any(b'PRIVATE-DATA-CANARY' in archive.read(name) for name in archive.namelist()))
