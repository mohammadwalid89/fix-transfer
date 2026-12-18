import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from runner.common import ROOT,read,write,jsonl,digest,append
from runner.adapters import Mock,Reply
from runner.session import Budget,Episodes,Infra
from runner.catalog import Catalog
from runner.cli import authorize

CFG=read(ROOT/'configs/mock.json')


class Runner(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=ROOT/'artifacts');self.out=Path(self.tmp.name);self.cat=Catalog()
        self.pid=self.cat.ids('dev')[0]
    def tearDown(self): self.tmp.cleanup()
    def test_infra_never_calls_scorer_and_requeues(self):
        with Budget(self.out,CFG) as budget:
            ep=Episodes(self.cat,budget,Mock(responses=[Reply(error='auth',error_kind='AUTH_ERROR')]))
            with patch('runner.session.metrics_for_episode',side_effect=AssertionError('scored infra')):
                row=ep.run(self.pid,'act')
            self.assertTrue(row['infra']);self.assertIsNone(row['strict'])
        with Budget(self.out,CFG,resume_usage_limit=True) as budget:
            subject=Mock();subject.fixture=True
            row=Episodes(self.cat,budget,subject).run(self.pid,'act')
            self.assertFalse(row['infra']);self.assertEqual(budget.state['episodes'],2)
    def test_usage_limit_stops_cleanly_and_persists(self):
        with Budget(self.out,CFG) as budget:
            row=Episodes(self.cat,budget,Mock(responses=["You've hit your limit"])).run(self.pid,'act')
            self.assertEqual(row['error_kind'],'USAGE_LIMIT');self.assertEqual(budget.state['calls'],1)
        with self.assertRaises(Infra):
            with Budget(self.out,CFG): pass
        self.assertEqual(read(self.out/'budget.json')['paused'],'USAGE_LIMIT')
    def test_call_cap_includes_every_role(self):
        cfg={**CFG,'max_calls':1}
        with Budget(self.out,cfg) as b:
            b.call(Mock(responses=['{}']),[],role='rca',task_id='one')
            with self.assertRaises(Infra): b.call(Mock(responses=['{}']),[],role='reflection',task_id='two')
            self.assertEqual(b.state['calls'],1)
    def test_episode_cap(self):
        cfg={**CFG,'max_episodes':1}
        subject=Mock();subject.fixture=True
        with Budget(self.out,cfg) as b:
            ep=Episodes(self.cat,b,subject);ep.run(self.pid,'act')
            with self.assertRaises(Infra): ep.run(self.pid,'hold')
    def test_completed_episode_is_reused(self):
        subject=Mock();subject.fixture=True
        with Budget(self.out,CFG) as b:
            ep=Episodes(self.cat,b,subject);a=ep.run(self.pid,'act');calls=b.state['calls']
            self.assertEqual(a,ep.run(self.pid,'act'));self.assertEqual(calls,b.state['calls'])
        with Budget(self.out,CFG) as b:
            a=Episodes(self.cat,b,Mock()).run(self.pid,'act');self.assertEqual(calls,b.state['calls'])
    def test_genuine_model_malformed_is_scored(self):
        with Budget(self.out,CFG) as b:
            row=Episodes(self.cat,b,Mock(responses=['not json','not json'])).run(self.pid,'act')
            self.assertFalse(row['infra']);self.assertFalse(row['strict']['pass'])
    def test_mid_episode_empty_report_invalidates_whole_episode(self):
        with Budget(self.out,CFG) as b:
            row=Episodes(self.cat,b,Mock(responses=[{'action':'escalate'},Reply(error='empty',error_kind='EMPTY_CONTENT')])).run(self.pid,'act')
            self.assertTrue(row['infra']);self.assertIsNone(row['strict'])
    def test_changed_config_refused_on_resume(self):
        with Budget(self.out,CFG): pass
        with self.assertRaises(ValueError):
            with Budget(self.out,{**CFG,'max_calls':CFG['max_calls']+1}): pass
    def test_interrupted_reservation_counts_and_requeues(self):
        with Budget(self.out,CFG) as b:
            b.state['calls']=1;b.state['episodes']=1;b.save()
            append(self.out/'calls.jsonl',{'event':'START','call':1,'task_id':'lost','role':'subject'})
            append(self.out/'attempts.jsonl',{'episode_id':'orphan','row':{'episode_id':'orphan','task_id':'lost'}})
        with Budget(self.out,CFG) as b:
            self.assertEqual(b.state['calls'],1)
            self.assertEqual(b.call_ends[-1]['error_kind'],'INTERRUPTED')
            self.assertTrue(b.episode_rows[-1]['infra'])
    def test_live_requires_owner_and_bound_config(self):
        cfg={**CFG,'subject':{'kind':'claude','model':'haiku'}}
        with self.assertRaises(PermissionError): authorize(cfg,None)
    def test_mock_authorization_does_not_unlock_live(self):
        self.assertFalse(authorize(CFG,None))
    def test_holdout_refused_in_learning_split(self):
        with Budget(self.out,CFG) as b:
            ep=Episodes(self.cat,b,Mock())
            with self.assertRaises(PermissionError): ep.run(self.cat.ids('holdout')[0],'hold',split='dev')
    def test_partial_journal_write_recovered_before_retry(self):
        with Budget(self.out,CFG) as b:
            b.state['calls']=1;b.save()
            append(self.out/'calls.jsonl',{'event':'START','call':1,'task_id':'lost','role':'subject'})
        with (self.out/'calls.jsonl').open('ab') as stream: stream.write(b'{"event":"END"')
        with Budget(self.out,CFG) as b:
            self.assertEqual(b.call_ends[-1]['error_kind'],'INTERRUPTED')
            self.assertEqual(b.state['calls'],1)
            self.assertEqual(jsonl(self.out/'recoveries.jsonl')[0]['file'],'calls.jsonl')
