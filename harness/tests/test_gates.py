import unittest
from unittest.mock import MagicMock,patch
from runner.common import ROOT,read
from runner.gates import verify_engine_context


class EngineGates(unittest.TestCase):
    def engine(self,split='dev',unlocked=False):
        engine=MagicMock();plan=read(ROOT/'plan_ft1.json');engine._approved.return_value=(plan,'sha')
        events=[{'event':'RUN_START','split':split,'plan_sha256':'sha','run_id':'synthetic-only'}]
        if unlocked: events.insert(0,{'event':'UNLOCK','by':'Mohammad','seal_hash':'synthetic-seal'})
        engine._events.return_value=events
        engine._sealed.return_value={'directory':str(ROOT/'cases/holdout'),'hash':'synthetic-seal'}
        return engine
    def test_active_dev_run(self):
        with patch('runner.gates.engine_state',return_value=self.engine()):
            self.assertEqual(verify_engine_context('dev')['split'],'dev')
    def test_split_mismatch_refused(self):
        with patch('runner.gates.engine_state',return_value=self.engine()):
            with self.assertRaises(PermissionError): verify_engine_context('holdout')
    def test_holdout_needs_owner_unlock(self):
        with patch('runner.gates.engine_state',return_value=self.engine('holdout')):
            with self.assertRaises(PermissionError): verify_engine_context('holdout')
    def test_unlocked_holdout_active_run(self):
        with patch('runner.gates.engine_state',return_value=self.engine('holdout',True)):
            self.assertEqual(verify_engine_context('holdout')['split'],'holdout')
    def test_finished_run_refused(self):
        engine=self.engine();engine._events.return_value.append({'event':'RUN_END','run_id':'synthetic-only'})
        with patch('runner.gates.engine_state',return_value=engine):
            with self.assertRaises(PermissionError): verify_engine_context('dev')
