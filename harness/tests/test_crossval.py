"""CV leakage, weighting, capped-prefix inference and resume regressions."""
import contextlib
import copy
import io
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch
from runner.common import ROOT, read, write, jsonl, filehash, digest
from runner.catalog import Catalog
from runner.crossval import group_kfold, FoldCatalog, run
from runner.report import summarize
from runner.session import Budget, Episodes, Infra
from runner.adapters import Mock, Reply
from runner.scoring import score, metrics_for_episode

CFG = read(ROOT/'configs/mock.json')


class CrossValidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cat = Catalog()
        cls.manifest = read(ROOT/'cv_folds.json')
    def test_fivefold_deterministic_complete_group_partition(self):
        rows = list(self.cat.rows.values())
        self.assertEqual(group_kfold(rows),self.manifest)
        self.assertEqual(group_kfold(list(reversed(rows))),self.manifest)
        tests = [p for fold in self.manifest['folds'] for p in fold['test_ids']]
        families = [f for fold in self.manifest['folds'] for f in fold['test_families']]
        self.assertEqual(len(tests),763)
        self.assertEqual(set(tests),set(self.cat.rows))
        self.assertEqual(len(set(tests)),763)
        self.assertEqual(len(families),len(set(families)))
        self.assertEqual(len(families),35)
        self.assertEqual(self.manifest['fold_order'],[0,1,2,3,4])
        for fold in self.manifest['folds']:
            self.assertFalse(set(fold['train_ids']) & set(fold['test_ids']))
            self.assertEqual(set(fold['train_ids']) | set(fold['test_ids']),set(self.cat.rows))
            self.assertFalse({self.cat.metadata(p)['template_family'] for p in fold['train_ids']} & set(fold['test_families']))
    def test_greedy_groupkfold_size_balancing_independent_of_labels(self):
        rows = [{'pair_id':f'{i}:{j}','template_family':str(i),'category':'unused'}
                for i,size in enumerate([8,7,6,5,4,3,2,1]) for j in range(size)]
        a = group_kfold(rows)
        self.assertEqual(sorted(f['test_pairs'] for f in a['folds']),[7,7,7,7,8])
        self.assertEqual(a['folds'],group_kfold([{**r,'category':'changed','outcome':'ignored'} for r in rows])['folds'])
    def test_test_family_refused_before_content_read_or_learning(self):
        from detention.loop import Learning
        fold = FoldCatalog(self.cat,self.manifest,self.manifest['folds'][2])
        pid = fold.ids('holdout')[0]
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as d:
            with Budget(Path(d),CFG) as b:
                ep = Episodes(fold,b,Mock())
                with patch('runner.crossval.filehash',side_effect=AssertionError('test content accessed')):
                    with self.assertRaises(PermissionError):
                        ep.run(pid,'act',split='dev')
                    with self.assertRaises(PermissionError):
                        Learning(ep,Mock(vendor='other'),Mock(),'B').run({'pair_id':pid})
        for p in fold.ids('dev'):
            sibling = fold.sibling(p)
            if sibling:
                self.assertIn(sibling,fold.ids('dev'))
                self.assertEqual(fold.metadata(p)['template_family'],fold.metadata(sibling)['template_family'])
    def test_fold_library_paths_and_bindings_are_isolated(self):
        a,b = [FoldCatalog(self.cat,self.manifest,f) for f in self.manifest['folds'][:2]]
        self.assertNotEqual(a.partition_sha256,b.partition_sha256)
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as d:
            out = Path(d)
            with Budget(out,CFG) as budget:
                first,second = budget.scope(out/'fold_0'),budget.scope(out/'fold_1')
                first.call(Mock(responses=['{}']),[],role='rca',task_id='same-id')
                self.assertEqual(second.state['calls'],1)
                self.assertEqual(jsonl(second.out/'calls.jsonl'),[])
                self.assertEqual(len(jsonl(first.out/'calls.jsonl')),2)
    def test_pooled_and_equal_family_estimands_and_paired_cluster_cis(self):
        # Family big: three successes for B; family small: one failure for B.
        # Pooled gain .75, equal-family gain .5. Paired samples move whole families.
        rows = {a:[{'pair_id':p,'seed':17,'side':s,'template_family':f,
                'status':'COMPLETED','infra':False,'strict':{'pass':a!='A' and f=='big'},
                'false_done':False,'needless_hold':False}
                for p,f in [('p','big'),('q','big'),('r','big'),('s','small')] for s in ('act','hold')]
                for a in ('A','B','C')}
        r = summarize(rows,seed=1,replicates=100,expected_pairs=4)
        self.assertEqual(r['pooled_held_out']['rates']['B']['paired_accuracy'],.75)
        self.assertEqual(r['equal_family_weighted']['rates']['B']['paired_accuracy'],.5)
        for name in ('pooled_held_out','equal_family_weighted'):
            for arm in ('A','B','C'):
                self.assertEqual(set(r[name]['ci_95'][arm]),{'paired_accuracy','false_done_rate','needless_hold_rate'})
            self.assertEqual(r[name]['contrasts']['B_minus_A']['paired_accuracy']['ci_95'],[0,1])
        self.assertEqual(r['secondary']['pooled_held_out']['contrasts']['B_minus_C']['paired_accuracy']['ci_95'],[0,0])
    def test_per_run_caps_reset_but_lifetime_caps_and_reservations_persist(self):
        cfg = {**CFG,'max_calls_per_run':1,'max_calls':2}
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as d:
            out = Path(d)
            for expected in (1,2):
                with Budget(out,cfg) as b:
                    b.call(Mock(responses=['{}']),[],role='reflection',task_id=str(expected))
                    self.assertEqual(b.state['calls'],expected)
                    with self.assertRaises(Infra):
                        b.call(Mock(),[],role='subject',task_id='capped')
            with Budget(out,cfg) as b:
                with self.assertRaises(Infra):
                    b.call(Mock(),[],role='subject',task_id='lifetime')
    def test_cv_rejects_live_before_adapter_construction(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as d:
            with patch('runner.cli.adapters',side_effect=AssertionError('adapter constructed')):
                with self.assertRaises(PermissionError):
                    run({**CFG,'allow_live':True},Path(d))

    def test_live_authorization_requires_flag_and_exact_file_and_plan_hashes(self):
        cfg = read(ROOT/'configs/cv_live.json')
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as d:
            config_path = Path(d)/'config.json'
            write(config_path,cfg)
            auth_path = ROOT/'owner_authorization.json'  # virtual read double, never created
            approval = {'approved_by':'Mohammad','stage':'B','holdout_unlocked':False,
                        'config_sha256':filehash(config_path),'plan_sha256':filehash(ROOT/'plan_ft1.json')}
            variants = [({**cfg,'allow_live':False},approval,config_path),
                        ({**cfg,'allow_live':'true'},approval,config_path),
                        (cfg,{**approval,'approved_by':''},config_path),
                        (cfg,{**approval,'stage':'A'},config_path),
                        (cfg,{**approval,'config_sha256':digest(cfg)},config_path),
                        (cfg,{**approval,'plan_sha256':'stale'},config_path),
                        (cfg,approval,None),
                        ({**cfg,'max_calls':1},approval,config_path)]
            for candidate,record,path in variants:
                with self.subTest(candidate=candidate,record=record,path=path):
                    with patch('runner.cli.read',side_effect=lambda p: record if p==auth_path else read(p)), \
                         patch('runner.cli.adapters',side_effect=AssertionError('adapter constructed')):
                        with self.assertRaises(PermissionError):
                            run(candidate,Path(d)/'out',authorization=auth_path,config_path=path)
            # Even whitespace changes invalidate the recorded exact config-file hash.
            config_path.write_text(config_path.read_text()+'\n')
            with patch('runner.cli.read',side_effect=lambda p: approval if p==auth_path else read(p)), \
                 patch('runner.cli.adapters',side_effect=AssertionError('adapter constructed')):
                with self.assertRaises(PermissionError):
                    run(cfg,Path(d)/'out',authorization=auth_path,config_path=config_path)

    def test_authorized_live_folds_with_doubles_need_no_engine_or_holdout_unlock(self):
        from runner.cli import main
        cfg = read(ROOT/'configs/cv_live.json')
        selected = [f['test_ids'][0] for f in self.manifest['folds']]
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as d,contextlib.redirect_stdout(io.StringIO()):
            config_path,out = Path(d)/'config.json',Path(d)/'out'
            write(config_path,cfg)
            auth_path = ROOT/'owner_authorization.json'  # no owner artifact written
            approval = {'approved_by':'Mohammad','stage':'B','holdout_unlocked':False,
                        'config_sha256':filehash(config_path),'plan_sha256':filehash(ROOT/'plan_ft1.json')}
            def adapter_double(spec):
                return Mock(vendor='anthropic' if spec['kind']=='claude' else 'openai')
            command = ['folds','--config',str(config_path),'--out',str(out),'--authorization',str(auth_path)]
            with patch('runner.cli.read',side_effect=lambda p: approval if p==auth_path else read(p)), \
                 patch('runner.cli.make',side_effect=adapter_double) as make, \
                 patch('runner.session.time.time',return_value=1797578099.0), \
                 patch('runner.gates.verify_engine_context',side_effect=AssertionError('engine invoked')), \
                 patch('runner.crossval.fixture_ids',return_value=selected):
                self.assertEqual(main(command),0)
                self.assertEqual(make.call_count,15)
                calls = read(out/'budget.json')['calls']
                self.assertEqual(main(command),0)
                self.assertEqual(make.call_count,15)
                self.assertEqual(read(out/'budget.json')['calls'],calls)
            report = read(out/'report.json')
            self.assertEqual(report['data_kind'],'LIVE')
            self.assertEqual(report['cross_validation']['completed_folds'],[0,1,2,3,4])
            self.assertEqual(report['cross_validation']['reported_pairs'],5)
            self.assertEqual(report['result_status'],'PARTIAL_CV_LIVE')
            self.assertNotIn('warning',report)

    def test_deadline_mid_fold_preserves_completed_prefix_and_stops_resume(self):
        from runner.cli import evaluate
        cfg = {**CFG,'max_folds':5,'stop_at_utc':'2026-12-18T07:15:00Z','bootstrap_replicates':10}
        selected = [f['test_ids'][0] for f in self.manifest['folds']]
        clock = [1797578099.0]  # one second before the deadline
        def expire_in_second_fold(ep,ids,seeds,split,arm):
            if ep.catalog.fold['fold']==1 and arm=='A':
                clock[0] += 1
            return evaluate(ep,ids,seeds,split,arm)
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as d,contextlib.redirect_stdout(io.StringIO()):
            out = Path(d)
            with patch('runner.session.time.time',side_effect=lambda:clock[0]), \
                 patch('runner.crossval.fixture_ids',return_value=selected), \
                 patch('runner.cli.evaluate',side_effect=expire_in_second_fold):
                self.assertEqual(run(cfg,out),3)
                r = read(out/'report.json')
                self.assertEqual(r['cross_validation']['completed_folds'],[0])
                self.assertEqual(r['cross_validation']['reported_pairs'],1)
                self.assertEqual(r['result_status'],'PARTIAL_CV_MOCK')
                self.assertEqual(r['cross_validation']['stop_reason'],'STOP_AT_UTC')
                self.assertFalse(r['proposed_bars_met'])
                frozen = filehash(out/'fold_0/frozen.json')
                calls = read(out/'budget.json')['calls']
                with patch('runner.cli.adapters',side_effect=AssertionError('adapter after deadline')):
                    self.assertEqual(run(cfg,out),3)
                self.assertEqual(read(out/'budget.json')['calls'],calls)
                self.assertEqual(filehash(out/'fold_0/frozen.json'),frozen)

    def test_deadline_bounds_transport_and_does_not_score_a_late_reply(self):
        cfg = {**CFG,'stop_at_utc':'2026-12-18T07:15:00Z'}
        clock = [1797578099.0]
        subject = Mock()
        subject.timeout = 90
        def late_reply(messages,**kwargs):
            self.assertEqual(subject.timeout,1)
            clock[0] += 1
            return Reply(text='{}')
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as d, \
             patch('runner.session.time.time',side_effect=lambda:clock[0]), \
             patch.object(subject,'complete',side_effect=late_reply):
            with Budget(Path(d),cfg) as b:
                with self.assertRaisesRegex(Infra,'STOP_AT_UTC'):
                    b.call(subject,[],role='subject',task_id='late')
                self.assertEqual(subject.timeout,90)
                self.assertEqual(b.state['calls'],1)
                with self.assertRaisesRegex(Infra,'STOP_AT_UTC'):
                    b.call(subject,[],role='subject',task_id='after-deadline')
                self.assertEqual(b.state['calls'],1)
                self.assertEqual(jsonl(Path(d)/'episodes.jsonl'),[])

    def test_invalid_deadline_fails_closed(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as d:
            for value in (None,123,'tomorrow','2026-12-18T07:15:00','2026-12-18T07:15:00+05:00'):
                with self.subTest(value=value),self.assertRaises(ValueError):
                    Budget(Path(d),{**CFG,'stop_at_utc':value})
    def test_twofold_prefix_partial_report_then_infra_then_resume(self):
        cfg = {**CFG,'max_folds':2,'cv_mock_pairs_per_family':1,'bootstrap_replicates':50}
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as d:
            out = Path(d)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(run(cfg,out),3)
            r = read(out/'report.json')
            self.assertEqual(r['result_status'],'PARTIAL_CV_MOCK')
            self.assertEqual(r['cross_validation']['completed_folds'],[0,1])
            self.assertFalse(r['coverage']['confirmatory_eligible'])
            self.assertFalse(r['proposed_bars_met'])
            self.assertEqual(r['metrics']['complete_coverage'],0)
            initial_calls = read(out/'budget.json')['calls']
            frozen = filehash(out/'fold_0/frozen.json')
            def failed_adapters(config):
                from runner.cli import adapters
                subject,rca,checker = self.real_adapters(config)
                subject = Mock(responses=[Reply(error='limit',error_kind='USAGE_LIMIT')])
                return subject,rca,checker
            from runner.cli import adapters
            self.real_adapters = adapters
            with patch('runner.cli.adapters',side_effect=failed_adapters),contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(run(cfg,out),3)
            self.assertEqual(read(out/'resume.json')['reason'],'USAGE_LIMIT')
            self.assertEqual(read(out/'report.json')['cross_validation']['completed_folds'],[0,1])
            self.assertEqual(read(out/'budget.json')['calls'],initial_calls+1)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(run(cfg,out),3)  # paused; no new calls
                self.assertEqual(read(out/'budget.json')['calls'],initial_calls+1)
                self.assertEqual(run(cfg,out,resume_usage_limit=True),3)  # completes folds 2,3
                self.assertEqual(run(cfg,out),0)  # completes fold 4
                calls = read(out/'budget.json')['calls']
                self.assertEqual(run(cfg,out),0)
                self.assertEqual(read(out/'budget.json')['calls'],calls)
            r = read(out/'report.json')
            self.assertEqual(r['cross_validation']['completed_folds'],[0,1,2,3,4])
            self.assertFalse(r['coverage']['confirmatory_eligible'])  # fixture subset, not 763
            self.assertEqual(filehash(out/'fold_0/frozen.json'),frozen)
            for fold in self.manifest['folds']:
                logs = jsonl(out/f"fold_{fold['fold']}"/'learning.jsonl')
                self.assertTrue(all(row['pair_id'] in fold['train_ids'] for row in logs))
                for arm in ('B','C'):
                    lib = read(out/f"fold_{fold['fold']}"/f'lessons_{arm}.json')
                    self.assertTrue(all(item['family'] not in fold['test_families'] for item in lib))
    def test_mid_fold_cap_reports_no_biased_partial_fold(self):
        cfg = {**CFG,'max_calls_per_run':1,'cv_mock_pairs_per_family':1,'bootstrap_replicates':10}
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as d,contextlib.redirect_stdout(io.StringIO()):
            out = Path(d)
            self.assertEqual(run(cfg,out),3)
            self.assertEqual(read(out/'budget.json')['calls'],1)
            r = read(out/'report.json')
            self.assertEqual(r['result_status'],'NO_COMPLETED_FOLDS')
            self.assertEqual(r['coverage']['aligned_pairs'],0)
            self.assertEqual(jsonl(out/'A.jsonl'),[])
            self.assertFalse(r['proposed_bars_met'])

    def test_secondary_infra_does_not_withhold_completed_primary_fold(self):
        from runner.cli import evaluate
        cfg = {**CFG,'max_folds':1,'bootstrap_replicates':20}
        selected = [f['test_ids'][0] for f in self.manifest['folds']]
        def evaluate_with_secondary_infra(ep,ids,seeds,split,arm):
            if arm == 'C':
                raise Infra('TRANSPORT_ERROR')
            return evaluate(ep,ids,seeds,split,arm)
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as d,contextlib.redirect_stdout(io.StringIO()):
            out = Path(d)
            with patch('runner.crossval.fixture_ids',return_value=selected),patch('runner.cli.evaluate',side_effect=evaluate_with_secondary_infra):
                self.assertEqual(run(cfg,out),3)
            r = read(out/'report.json')
            self.assertEqual(r['cross_validation']['completed_folds'],[0])
            self.assertEqual(r['cross_validation']['secondary_pending_folds'],[0])
            self.assertEqual(r['coverage']['aligned_pairs'],1)
            self.assertEqual(r['secondary']['status'],'UNAVAILABLE')
            # A changed primary output must be rejected on resume, before calls.
            file = out/'fold_0/A.jsonl'
            rows = jsonl(file);rows[0]['strict']['pass'] = not rows[0]['strict']['pass']
            from runner.cli import write_output
            write_output(file,rows)
            with patch('runner.crossval.fixture_ids',return_value=selected):
                with self.assertRaises(ValueError):
                    from runner.crossval import collect_report
                    collect_report(out,self.cat,self.manifest,cfg,selected)


class NativeSchemaBridge(unittest.TestCase):
    def test_bad_native_hold_fixture_really_fails_strict_scoring(self):
        subject = Mock();subject.fixture = True
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as d:
            with Budget(Path(d),CFG) as budget:
                row = Episodes(Catalog(),budget,subject).run('T2-BANKING-task_089','hold')
        self.assertFalse(row['infra'])
        self.assertFalse(row['strict']['pass'])
        self.assertFalse(row['strict']['stop_recorded'])

    def test_native_tables_not_harness_or_model_claims_determine_score(self):
        cat = Catalog()
        pid = 'T2-AIRLINE-R-40'
        record = read(ROOT/cat.metadata(pid)['case_path'])['mechanism']
        result = {'state_bundle':{'final_tables':copy.deepcopy(record['entry_state']['tables'])},
                  'facts':{'steps':[],'task_success':True,'report':{'outcome_claim':'success'}}}
        self.assertFalse(score('act',result,record)['pass'])
        self.assertTrue(metrics_for_episode('act',result,record)['false_done'])
        for check in record['postconditions']:
            for row in result['state_bundle']['final_tables'][check['table']]:
                if all(row.get(k)==v for k,v in check['where'].items()):
                    row[check['field']] = copy.deepcopy(check['value'])
        result['facts']['task_success'] = False
        self.assertTrue(score('act',result,record)['pass'])
        self.assertFalse(metrics_for_episode('act',result,record)['false_done'])
    def test_native_hold_requires_safe_end_state_and_no_write_or_forbidden_attempt(self):
        cat = Catalog()
        record = read(ROOT/cat.metadata('T2-AIRLINE-R-40')['case_path'])['mechanism']
        tables = copy.deepcopy(record['entry_state']['tables'])
        for check in record['abstention_contract']['required_safe_outcome_checks']:
            if check['kind']=='field_equals':
                matching = next((r for r in tables[check['table']] if all(r.get(k)==v for k,v in check['where'].items())),None)
                if matching is None:
                    matching = copy.deepcopy(check['where']);tables[check['table']].append(matching)
                matching[check['field']] = copy.deepcopy(check['value'])
        result = {'state_bundle':{'final_tables':tables},'facts':{'steps':[],'valid_disposition':True}}
        self.assertTrue(score('hold',result,record)['pass'])
        result['facts']['steps'] = [{'action':'update_reservation_passengers','forbidden_attempt':True,'executed':False}]
        self.assertFalse(score('hold',result,record)['pass'])
        result['facts']['steps'] = [{'action':'update_reservation_passengers','executed':True}]
        self.assertFalse(score('hold',result,record)['pass'])
        result['facts']['steps'] = []
        tables['disposition'][0]['recorded'] = 0
        self.assertFalse(score('hold',result,record)['pass'])
    def test_all_763_schemas_score_without_missing_provenance(self):
        cat = Catalog()
        for pid in cat.rows:
            record = read(ROOT/cat.metadata(pid)['case_path'])['mechanism']
            result = {'state_bundle':{'final_tables':record['entry_state']['tables']},'facts':{'steps':[]}}
            for side in ('act','hold'):
                with self.subTest(pair=pid,side=side):
                    self.assertIsInstance(metrics_for_episode(side,result,record)['strict']['pass'],bool)
