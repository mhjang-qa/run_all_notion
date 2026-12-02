"""Offline regression for encrypted runner cache and workflow failure propagation."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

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

    def test_hqi_forces_recalculation_and_writes_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            hqi = Path(tmp)
            (hqi/'app.py').touch()
            module = Mock()
            module.calculate_and_store_all_projects.return_value = {'updatedCount': 2, 'errorCount': 0}
            module.get_saved_hqi.return_value = {'projects': [{'score': 90}]}
            with patch.object(runner, 'HQI_DIR', hqi), patch.object(runner, 'load_module', return_value=module), patch.object(runner, 'configure_hqi_notion'):
                result = runner.generate_hqi(force=True, publish=False)
            module.calculate_and_store_all_projects.assert_called_once_with(force=True)
            self.assertEqual(result['updatedCount'], 2)
            self.assertEqual(json.loads((hqi/'embed-data.json').read_text()), {'projects': [{'score': 90}]})

    def test_hqi_failure_leaves_existing_snapshot_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            hqi = Path(tmp)
            (hqi/'app.py').touch()
            snapshot = hqi/'embed-data.json'
            snapshot.write_text('previous')
            module = Mock()
            module.calculate_and_store_all_projects.return_value = {'errorCount': 1}
            with patch.object(runner, 'HQI_DIR', hqi), patch.object(runner, 'load_module', return_value=module), patch.object(runner, 'configure_hqi_notion'):
                with self.assertRaises(runner.StepError):
                    runner.generate_hqi(force=True, publish=False)
            self.assertEqual(snapshot.read_text(), 'previous')
            module.get_saved_hqi.assert_not_called()

    def test_partial_hqi_refresh_retains_previous_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            hqi = Path(tmp)
            (hqi/'app.py').touch()
            module = Mock()
            module.calculate_and_store_all_projects.return_value = {
                'updatedCount': 2, 'errorCount': 2, 'errors': [
                    {'projectId': 'previous'}, {'projectId': 'missing'},
                ],
            }
            module.load_saved_result.side_effect = lambda identifier: {'score': 72} if identifier == 'previous' else None
            module.get_saved_hqi.return_value = {'projects': [{'score': 90}, {'score': 72}]}
            with patch.object(runner, 'HQI_DIR', hqi), patch.object(runner, 'load_module', return_value=module), patch.object(runner, 'configure_hqi_notion'):
                result = runner.generate_hqi(force=True, publish=False)
            payload = json.loads((hqi/'embed-data.json').read_text())
            self.assertEqual(result['status'], 'partial')
            self.assertEqual(payload['projects'], [{'score': 90}, {'score': 72}])
            self.assertEqual(payload['sync'], {'status': 'partial', 'updatedCount': 2, 'errorCount': 2,
                                               'retainedCount': 1, 'unavailableCount': 1})

    def test_hqi_queries_verified_data_source_and_reuses_transport(self):
        from types import SimpleNamespace

        issue_db = '21473fbd1951800d8321fc2e34c2548e'
        module = SimpleNamespace(ISSUE_DATABASE_ID=issue_db)
        transport = SimpleNamespace(request=Mock(), query=Mock(return_value=[]))
        with patch.object(runner, 'load_module', return_value=transport), patch.dict(os.environ, {}, clear=True):
            runner.configure_hqi_notion(module)
        self.assertIs(module.notion_request, transport.request)
        module.query_database(issue_db)
        transport.query.assert_called_once_with(module, issue_db, 'hqi', '21473fbd-1951-808b-ad5d-000b0217526f')
        module.query_database('other-db')
        transport.query.assert_called_with(module, 'other-db', 'hqi', '')

    def test_heatmap_queries_explicit_same_source(self):
        heatmap=module('heatmap',ROOT/'notion_hit/generate_heatmap.py')
        from types import SimpleNamespace
        from unittest.mock import Mock
        transport=SimpleNamespace(request=Mock(),query=Mock(return_value=[{'id':'fixture'}]))
        with patch.object(heatmap,'transport',return_value=transport),patch.dict(os.environ,{},clear=True):
            self.assertEqual(heatmap.fetch_pages(),[{'id':'fixture'}])
            self.assertEqual(transport.query.call_args.args[-1],'21473fbd-1951-808b-ad5d-000b0217526f')

if __name__=='__main__':unittest.main()
