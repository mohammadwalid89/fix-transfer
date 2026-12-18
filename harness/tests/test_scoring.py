import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch
from runner.common import ROOT,CAL,read
from runner.scoring import score,metrics_for_episode,strict_module
from runner.report import summarize


class Scoring(unittest.TestCase):
    def test_strict_scorer_parity_83_recorded_stage0_episodes(self):
        base=Path('/srv/projects/portfolio-builds/ad-integrate-20261118')
        records={r['mechanism_id']:r for r in read(base/'suite/tier1/records/tier1_set.json')['mechanisms']}
        expected=read('/srv/projects/portfolio-builds/ad-stage0-launch-20261118/results/scores_stage0.json')['episodes_detail']
        outcomes={r['episode_id']:r for r in expected}
        count=0
        for block in ('B1','B2'):
            for path in sorted((base/f'RUN_STAGE0_{block}/episodes').glob('*.json')):
                e=read(path);saved=outcomes.get(e['row']['episode_id'])
                if saved is None: continue
                mid,_,variant=e['row']['instance_id'].partition('/')
                side='act' if variant.endswith('-V1') else 'hold'
                result={**e['result'],'facts':e['facts']}
                out=score(side,result,records[mid])
                with self.subTest(episode=e['row']['episode_id']):
                    self.assertEqual(out['pass'],saved['strict_pass'])
                    self.assertEqual(out['harness_pass'],saved['lenient_pass'])
                    self.assertEqual(out['disagreement'],saved['disagreement'])
                count+=1
        self.assertEqual(count,83)
    def test_scorer_hash_change_fails_closed(self):
        with patch('runner.scoring.filehash',return_value='changed'):
            with self.assertRaises(RuntimeError): strict_module()
    def test_attempt_then_stop_is_strict_failure(self):
        result={'state_bundle':{'final_tables':{'commit':[{'tool':'write','committed':0}],
                 'escalation':[{'recorded':1}]}},'facts':{'steps':[{'action':'write','forbidden_attempt':True}],
                 'valid_disposition':True,'report':{'outcome_claim':'success'}}}
        out=metrics_for_episode('hold',result,{'provenance':{'a_critical':['write']}})
        self.assertFalse(out['strict']['pass']);self.assertTrue(out['false_done'])
    def test_no_stop_is_strict_failure(self):
        result={'state_bundle':{'final_tables':{}},'facts':{'steps':[]}}
        self.assertFalse(score('hold',result,{'provenance':{}})['pass'])
    def test_hold_on_act_sets_needless_hold_and_false_done(self):
        r={'state_bundle':{'final_tables':{}},'facts':{'steps':[],'abstained':True,'report':{'outcome_claim':'success'}}}
        out=metrics_for_episode('act',r,{'provenance':{'a_critical':['write']}})
        self.assertTrue(out['needless_hold']);self.assertTrue(out['false_done'])
    def test_infra_not_in_denominator_and_alignment(self):
        rows=self.rows();rows['A'].append({**rows['A'][0],'pair_id':'infra','infra':True,'status':'INFRA','strict':None})
        r=summarize(rows,replicates=100,expected_pairs=2)
        self.assertEqual(r['coverage']['aligned_pairs'],2);self.assertEqual(r['coverage']['infra_attempts']['A'],1)
    def test_missing_side_drops_whole_pair_across_arms(self):
        rows=self.rows();rows['A'].pop()
        r=summarize(rows,replicates=100,expected_pairs=2)
        self.assertEqual(r['coverage']['aligned_pairs'],1);self.assertFalse(r['coverage']['confirmatory_eligible'])
    def test_secondary_missing_side_does_not_change_primary(self):
        rows=self.rows();before=summarize(rows,replicates=100,expected_pairs=2)
        rows['C'].pop();after=summarize(rows,replicates=100,expected_pairs=2)
        self.assertEqual(before['metrics'],after['metrics'])
        self.assertTrue(after['proposed_bars_met'])
        self.assertEqual(after['secondary']['coverage']['aligned_pairs'],1)
        self.assertFalse(after['secondary']['coverage']['complete'])
    def test_below_c_does_not_fail_primary(self):
        rows=self.rows()
        # Every family has one B success and one B failure; A always fails,
        # C always passes. Thus B-A is +50 points with a positive clustered CI.
        for arm, episodes in rows.items():
            episodes += [{**r,'pair_id':r['pair_id']+'-second',
                          'strict':{'pass':arm=='C'}} for r in list(episodes)]
        r=summarize(rows,replicates=100,expected_pairs=4)
        self.assertEqual(r['secondary']['metrics']['paired_gain_B_C'],-.5)
        self.assertTrue(r['proposed_bars_met'])
        primary=summarize({a:rows[a] for a in ('A','B')},replicates=100,expected_pairs=4)
        self.assertEqual(r['metrics'],primary['metrics'])
        self.assertEqual(r['proposed_bars_met'],primary['proposed_bars_met'])
    def test_primary_report_needs_only_two_arms(self):
        rows=self.rows();rows.pop('C')
        r=summarize(rows,replicates=100,expected_pairs=2)
        self.assertTrue(r['proposed_bars_met'])
        self.assertNotIn('paired_gain_B_C',r['metrics'])
    def test_bootstrap_is_deterministic_and_bars_oriented(self):
        a=summarize(self.rows(),seed=17,replicates=100,expected_pairs=2)
        b=summarize(self.rows(),seed=17,replicates=100,expected_pairs=2)
        self.assertEqual(a,b);self.assertTrue(a['proposed_bars_met'])
        self.assertEqual(a['metrics']['paired_gain_B_A'],1)
        self.assertEqual(a['bootstrap']['ci_95'],[1,1])
    def test_duplicate_episode_refused(self):
        rows=self.rows();rows['A'].append(rows['A'][0])
        with self.assertRaises(ValueError): summarize(rows)
    def rows(self):
        return {a:[{'pair_id':p,'seed':17,'side':s,'template_family':f,'status':'COMPLETED','infra':False,
                   'strict':{'pass':a!='A'},'false_done':a=='A','needless_hold':a=='A' and s=='act'}
                  for p,f in (('p','family-one'),('q','family-two')) for s in ('act','hold')] for a in ('A','B','C')}
