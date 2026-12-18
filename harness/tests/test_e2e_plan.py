import importlib
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext
from unittest.mock import patch
from pathlib import Path
from runner.common import ROOT,read,jsonl,filehash,digest


class E2E(unittest.TestCase):
    def test_mock_dev_learning_holdout_full_report_and_resume(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as out:
            cmd=[sys.executable,'-B','-m','runner.cli','mock-e2e','--out',out]
            proc=subprocess.run(cmd,cwd=ROOT,capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            out=Path(out);report=read(out/'report.json')
            self.assertEqual(report['data_kind'],'MOCK');self.assertEqual(report['coverage']['aligned_pairs'],6)
            self.assertTrue(report['coverage']['confirmatory_eligible'])
            lessons=jsonl(out/'learning.jsonl')
            self.assertTrue(lessons);self.assertTrue(all(r['split']=='dev' for r in lessons))
            episodes=jsonl(out/'episodes.jsonl')
            self.assertEqual({r['arm'] for r in episodes if r['split']=='holdout'},{'A','B','C'})
            frozen=filehash(out/'frozen.json');calls=read(out/'budget.json')['calls']
            for arm in ('A','B'):
                decisions=jsonl(out/f'decisions_{arm}.jsonl')
                self.assertEqual(len(decisions),12)
                self.assertEqual({r['decision'] for r in decisions} - {True,False},set())
            self.assertEqual([r['id'] for r in jsonl(out/'decisions_A.jsonl')],
                             [r['id'] for r in jsonl(out/'decisions_B.jsonl')])
            proc=subprocess.run(cmd,cwd=ROOT,capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            self.assertEqual(calls,read(out/'budget.json')['calls']);self.assertEqual(frozen,filehash(out/'frozen.json'))
    def test_plan_validates_with_real_rengine_without_registration(self):
        sys.path.insert(0,'/srv/projects/portfolio-builds/research-engine')
        from rengine.engine import validate_plan
        validate_plan(read(ROOT/'plan_ft1.json'))
        self.assertFalse((ROOT/'REGISTRY.jsonl').exists())
    def test_primary_plan_bars_and_secondary_declaration(self):
        p=read(ROOT/'plan_ft1.json')
        self.assertEqual(p['arms'],['A','B'])
        self.assertEqual(p['pass_bars'],{'paired_gain_B_A':.08,'ci_positive_B_A':1,
            'needless_hold_margin':0,'false_done_margin':0,'complete_coverage':1})
        self.assertNotIn('paired_gain_B_C',p['metrics'])
        self.assertFalse(p['secondary_comparison']['affects_primary_verdict'])
        self.assertIn(p['exploratory_outputs']['C'],p['outputs']['A'])
    def test_real_engine_two_arm_critic_and_validated_verdict_with_synthetic_metrics(self):
        # Exercise real engine decision/label logic without registering, approving,
        # unlocking or running any experiment. All owner/run state is a test double.
        sys.path.insert(0,'/srv/projects/portfolio-builds/research-engine')
        from rengine.engine import Engine
        from runner.common import append,write
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as d:
            root=Path(d);engine=Engine(root);plan=read(ROOT/'plan_ft1.json')
            for arm in plan['arms']:
                append(root/f'{arm}.jsonl',{'id':'synthetic-only','decision':arm=='B'})
            (root/'scorer.py').write_text('# synthetic scorer boundary\n')
            starts={a:{'run_id':'fixture-'+a} for a in plan['arms']}
            ends={r['run_id']:{'exit_code':0,'output_hashes':{}} for r in starts.values()}
            records=[]
            def record(name,event,**data):
                row={'event':event,**data};records.append(row);return row
            def events(experiment_id,event=None):
                if event=='UNLOCK': return [{'event':'UNLOCK'}]
                return [r for r in records if event is None or r['event']==event]
            def execute(command,out,err,*,env,timeout):
                write(env['RENGINE_METRICS_FILE'],{**plan['pass_bars'],'paired_gain_B_A':.10})
                return 0
            with patch.multiple(engine,locked=lambda:nullcontext(),_approved=lambda _: (plan,'fixture-sha'),
                 _config=lambda:{},_events=events,_runs=lambda *_:(starts,ends),_append=record,
                 _holdout_gate=lambda _:None,_registered=lambda _:None,_resources=lambda _:([0],1024),
                 _wrapped=lambda *args:(['synthetic-only'],'test-double'),_execute=execute):
                critic=engine.critic_arms(plan['id'],['A.jsonl','B.jsonl'])
                self.assertFalse(critic['blocked'])
                self.assertEqual(critic['count'],1)
                self.assertEqual(engine.verdict(plan['id'],'scorer.py')['label'],'VALIDATED_BOUNDED_EFFECT')
            self.assertFalse((root/'REGISTRY.jsonl').exists())
            self.assertFalse((root/'LOG.jsonl').exists())
    def test_plan_split_binding_and_fallback_disclosure(self):
        p=read(ROOT/'plan_ft1.json');split=read(ROOT/'split.json')
        self.assertEqual(p['split_sha256'],filehash(ROOT/'split.json'))
        self.assertEqual(p['split_constraint_result'],split['selection'])
        for side,counts in split['counts'].items():
            for k,v in counts.items():self.assertEqual(p['actual_split'][f'{side}_{k}'],v)
            self.assertEqual(p['splits'][side],counts['pairs']/763)
        self.assertIn('split_salt_v2.txt',p['inputs'])

    def test_unsigned_approval_request_hashes(self):
        req=read(ROOT/'approval_request.json')
        self.assertEqual(req['approved_by'],'')
        self.assertFalse(req['holdout_unlocked'])
        self.assertEqual(req['plan_sha256'],filehash(ROOT/'plan_ft1.json'))
        self.assertEqual(req['config_sha256'],digest(read(ROOT/'configs/stage_b.json')))
    def test_cv_live_config_keeps_stage_b_caps_and_different_provider_models(self):
        stage=read(ROOT/'configs/stage_b.json');cv=read(ROOT/'configs/cv_live.json')
        self.assertEqual(cv,{**stage,'subject':{**stage['subject'],'model':'claude-haiku-5-5'},
                             'stop_at_utc':'2026-12-18T07:15:00Z'})
        self.assertEqual(cv['max_folds'],5)
        self.assertNotIn('cv_mock_pairs_per_family',cv)
    def test_unsigned_cv_request_binds_exact_config_file_and_plan(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as d:
            output=Path(d)/'unsigned_request.json'
            proc=subprocess.run([sys.executable,'-B','scripts/approval_request.py','--config','configs/cv_live.json',
                                 '--out',str(output)],cwd=ROOT,capture_output=True,text=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            req=read(output)
            self.assertEqual(req['approved_by'],'')
            self.assertFalse(req['execution_authorized'])
            self.assertFalse(req['holdout_unlocked'])
            self.assertEqual(req['config_sha256'],filehash(ROOT/'configs/cv_live.json'))
            self.assertEqual(req['plan_sha256'],filehash(ROOT/'plan_ft1.json'))
    def test_no_owner_approval_artifact_created(self):
        self.assertFalse((ROOT/'owner_authorization.json').exists())
        self.assertFalse((ROOT/'owner.token').exists())
    def test_rengine_metrics_file_contract(self):
        from scripts.rengine_score import run_score
        from runner.common import write,append
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as d:
            root=Path(d);plan=read(ROOT/'plan_ft1.json');plan['bootstrap_replicates']=100
            write(root/'plan.json',plan);write(root/'split.json',{'pairs':{'dev':['synthetic-p','synthetic-q']}})
            for a in ('A','B','C'):
                for pid in ('synthetic-p','synthetic-q'):
                    for side in ('act','hold'):
                        append(root/'runs'/f'{a}.jsonl',{'pair_id':pid,'seed':17,'side':side,'template_family':pid,
                               'arm':a,'split':'dev','phase':'evaluation','status':'COMPLETED','infra':False,
                               'strict':{'pass':a!='A'},'false_done':a=='A','needless_hold':False})
            env={'RENGINE_PLAN':str(root/'plan.json'),'RENGINE_SPLIT':'dev',
                 'RENGINE_METRICS_FILE':str(root/'metrics.json'),'RENGINE_RUN_IDS':'["synthetic-only"]'}
            run_score(root,env)
            metrics=read(root/'metrics.json')
            self.assertEqual(set(metrics),set(plan['metrics']));self.assertEqual(metrics['complete_coverage'],1)
            self.assertEqual(metrics['paired_gain_B_A'],1)
            self.assertEqual(read(root/'runs/report_dev.json')['secondary']['metrics']['paired_gain_B_C'],0)
            (root/'runs/C.jsonl').unlink()
            report=run_score(root,env)
            self.assertEqual(read(root/'metrics.json'),metrics)
            self.assertEqual(report['secondary']['status'],'UNAVAILABLE')
    def test_rengine_scorer_refuses_incomplete_arms(self):
        from scripts.rengine_score import run_score
        from runner.common import write
        with tempfile.TemporaryDirectory(dir=ROOT/'artifacts') as d:
            root=Path(d);write(root/'plan.json',read(ROOT/'plan_ft1.json'))
            write(root/'split.json',{'pairs':{'holdout':['synthetic-only']}})
            with self.assertRaises(ValueError): run_score(root,{'RENGINE_PLAN':str(root/'plan.json'),
               'RENGINE_SPLIT':'holdout','RENGINE_METRICS_FILE':str(root/'metrics.json')})
