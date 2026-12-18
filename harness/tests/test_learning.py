import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from runner.common import ROOT,read,jsonl,write
from runner.adapters import Mock
from runner.session import Budget,Episodes
from runner.catalog import Catalog
from detention.library import Library,validate_lesson
from detention.loop import Learning,validate_rca,MOCK_LESSON
from runner.cli import freeze,evaluate

CFG=read(ROOT/'configs/mock.json')


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=ROOT/'artifacts');self.out=Path(self.tmp.name);self.cat=Catalog()
    def tearDown(self): self.tmp.cleanup()
    def failure(self,b):
        # Deterministically find a scripted dev failure; no live calls.
        subject=Mock();subject.fixture=True
        ep=Episodes(self.cat,b,subject)
        for pid in self.cat.ids('dev')[:20]:
            row=ep.run(pid,'act')
            if not row['strict']['pass']: return ep,row
        self.fail('fixture failure missing')
    def critics(self):
        a=Mock(vendor='mock-critic');a.fixture=True
        c=Mock(vendor='mock-checker');c.fixture=True
        return a,c
    def test_detention_checked_and_proven_before_install(self):
        with Budget(self.out,CFG) as b:
            ep,f=self.failure(b);rca,checker=self.critics()
            row=Learning(ep,rca,checker,'B').run(f)
            self.assertEqual(row['status'],'INSTALLED');self.assertTrue(row['check']['accept']);self.assertTrue(row['proof_pass'])
            self.assertEqual(len(row['sibling_results']),2)
            self.assertEqual(len(Library(self.out/'lessons_B.json').items),1)
            roles=[r['role'] for r in b.call_ends]
            self.assertIn('rca',roles);self.assertIn('independent_check',roles)
    def test_reflection_is_subject_only_no_rca_or_check(self):
        with Budget(self.out,CFG) as b:
            ep,f=self.failure(b);rca,checker=self.critics()
            row=Learning(ep,rca,checker,'C').run(f)
            roles=[r['role'] for r in b.call_ends]
            self.assertEqual(row['status'],'INSTALLED');self.assertIn('reflection',roles)
            self.assertNotIn('rca',roles);self.assertNotIn('independent_check',roles)
    def test_same_provider_rca_refused(self):
        with Budget(self.out,CFG) as b:
            ep,f=self.failure(b)
            with self.assertRaises(ValueError): Learning(ep,Mock(),Mock(),'B')
    def test_checker_rejection_never_installs(self):
        with Budget(self.out,CFG) as b:
            ep,f=self.failure(b);rca,_=self.critics()
            checker=Mock(responses=[{'accept':False,'reasons':['Unsupported mechanism']}])
            row=Learning(ep,rca,checker,'B').run(f)
            self.assertEqual(row['status'],'REJECTED');self.assertFalse((self.out/'lessons_B.json').exists())
            self.assertNotIn('proof_task',row)
    def test_unproven_detention_lesson_never_installs(self):
        with Budget(self.out,CFG) as b:
            ep,f=self.failure(b);rca,checker=self.critics()
            with patch.object(ep,'run',return_value={**f,'task_id':'probe','strict':{'pass':False}}):
                row=Learning(ep,rca,checker,'B').run(f)
            self.assertEqual(row['status'],'UNPROVEN');self.assertFalse((self.out/'lessons_B.json').exists())
    def test_c_does_not_gate_on_replay(self):
        with Budget(self.out,CFG) as b:
            ep,f=self.failure(b);rca,checker=self.critics()
            with patch.object(ep,'run',return_value={**f,'task_id':'probe','strict':{'pass':False}}):
                row=Learning(ep,rca,checker,'C').run(f)
            self.assertEqual(row['status'],'INSTALLED');self.assertFalse(row['proof_pass'])
    def test_holdout_cannot_enter_learning(self):
        with Budget(self.out,CFG) as b:
            ep,f=self.failure(b);rca,checker=self.critics();f={**f,'pair_id':self.cat.ids('holdout')[0],'split':'holdout'}
            with self.assertRaises(PermissionError): Learning(ep,rca,checker,'B').run(f)
    def test_fabricated_evidence_rejected(self):
        with self.assertRaises(ValueError): validate_rca({'earliest_divergence_step':1,'mechanism':'x',
            'evidence_quotes':['not present'],'lesson':MOCK_LESSON},{'steps':[]},self.cat)
    def test_lesson_identifier_and_answer_filters(self):
        for policy in ('Use case '+self.cat.ids('dev')[0], 'Set amount to 100', 'Send to a@example.com'):
            with self.assertRaises(ValueError): validate_lesson({'trigger':'an action is requested','policy':policy},self.cat)
    def test_lesson_requires_trigger(self):
        with self.assertRaises(ValueError): validate_lesson({'policy':'Check first'},self.cat)
    def test_library_dedupe_and_unseen_family_retrieval(self):
        lib=Library(self.out/'lessons.json');meta=self.cat.metadata(self.cat.ids('dev')[0])
        a=lib.add(MOCK_LESSON,meta,'f','B');b=lib.add(MOCK_LESSON,meta,'g','B')
        self.assertEqual(a,b);self.assertEqual(len(lib.items),1)
        self.assertTrue(lib.retrieve(self.cat.metadata(self.cat.ids('holdout')[0])))
    def test_learning_idempotent(self):
        with Budget(self.out,CFG) as b:
            ep,f=self.failure(b);rca,checker=self.critics();loop=Learning(ep,rca,checker,'B')
            first=loop.run(f);n=b.state['calls'];self.assertEqual(first,loop.run(f));self.assertEqual(n,b.state['calls'])
    def test_freeze_refuses_missing_baseline(self):
        with self.assertRaises(ValueError): freeze(self.out,self.cat,CFG,self.cat.ids('dev')[:2])
