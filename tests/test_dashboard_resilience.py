"""Offline regression for encrypted runner cache and workflow failure propagation."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
cache=module('dashboard_cache',ROOT/'.github/scripts/dashboard_cache.py')
runner=module('notion_runner',ROOT/'run_all_notion.py')

class CacheTests(unittest.TestCase):
    def test_authenticated_encryption_and_tamper_rejection(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'NOTION_TOKEN':'fixture-token'}):
            data=Path(tmp)/'data';data.mkdir();encrypted=Path(tmp)/'cache.enc'
            original={'status':'ok','data':[{'title':'PRIVATE FIXTURE'}]}
            (data/'defects.json').write_text(json.dumps(original))
            with patch.object(cache,'DATA',data),patch.object(cache,'CACHE',encrypted):
                cache.save();self.assertNotIn(b'PRIVATE FIXTURE',encrypted.read_bytes())
                (data/'defects.json').unlink();cache.restore()
                self.assertEqual(json.loads((data/'defects.json').read_text()),original)
                raw=encrypted.read_bytes();encrypted.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
                (data/'defects.json').unlink();cache.restore()
                self.assertFalse((data/'defects.json').exists())

    def test_runner_propagates_dashboard_subprocess_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp);(path/'generate_defect_dashboard.py').touch()
            with patch.object(runner,'DEFECT_DASHBOARD_DIR',path),patch.object(runner,'run_command',side_effect=runner.StepError('collection failed')):
                with self.assertRaises(runner.StepError):runner.generate_defect_dashboard(True,30)

    def test_heatmap_queries_explicit_same_source(self):
        heatmap=module('heatmap',ROOT/'notion_hit/generate_heatmap.py')
        from types import SimpleNamespace
        from unittest.mock import Mock
        transport=SimpleNamespace(request=Mock(),query=Mock(return_value=[{'id':'fixture'}]))
        with patch.object(heatmap,'transport',return_value=transport),patch.dict(os.environ,{},clear=True):
            self.assertEqual(heatmap.fetch_pages(),[{'id':'fixture'}])
            self.assertEqual(transport.query.call_args.args[-1],'21473fbd-1951-808b-ad5d-000b0217526f')

if __name__=='__main__':unittest.main()
