import hashlib
import itertools
from collections import Counter, defaultdict
from fractions import Fraction
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from runner.common import ROOT, digest, read, filehash, write
from runner.catalog import Catalog
from cases.build import split_families
from runner.native import build


class Cases(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.cat=Catalog()
    def test_split_determinism_and_order(self):
        rows=list(self.cat.rows.values());salt=(ROOT/'split_salt.txt').read_text().strip()
        a=split_families(rows,salt);b=split_families(list(reversed(rows)),salt)
        self.assertEqual(a,b);self.assertEqual(a['families'],self.cat.split['families'])
    def test_salt_changes_ranking(self):
        rows=list(self.cat.rows.values())
        self.assertNotEqual(split_families(rows,'one')['family_order'],split_families(rows,'two')['family_order'])
        symmetric=self.synthetic([25]*12)
        self.assertNotEqual(split_families(symmetric,'one')['families'],
                            split_families(symmetric,'two')['families'])
    def test_no_pair_or_family_leakage(self):
        c=self.cat
        self.assertFalse(set(c.ids('dev')) & set(c.ids('holdout')))
        self.assertFalse(set(c.split['families']['dev']) & set(c.split['families']['holdout']))
        self.assertEqual(len(c.ids('dev'))+len(c.ids('holdout')),763)
        self.assertEqual(c.split['selection']['failed_constraints'],['holdout_pair_band'])
        self.assertEqual(c.split['selection']['pair_band_distance'],9)
        self.assertEqual(len(c.ids('holdout')),191)
        self.assertGreaterEqual(len(c.split['families']['holdout']),10)
        self.assertLessEqual(c.split['selection']['largest_holdout_family_share'],.25)
    def test_salt_rotation_and_permissions(self):
        salts=[ROOT/name for name in ('split_salt.txt','split_salt_v1.txt','split_salt_v2.txt')]
        self.assertEqual(len({p.read_bytes() for p in salts}),3)
        for p in salts:self.assertEqual(p.stat().st_mode & 0o777,0o600)
        self.assertEqual(hashlib.sha256(salts[0].read_text().strip().encode()).hexdigest(),self.cat.split['salt_sha256'])
        v2=read(ROOT/'artifacts/split_v2.json')
        self.assertEqual(hashlib.sha256(salts[2].read_text().strip().encode()).hexdigest(),v2['salt_sha256'])
    def test_balance_metadata_and_physical_membership(self):
        for side in ('dev','holdout'):
            self.assertEqual({p.stem for p in (ROOT/'cases'/side).glob('*.json')},set(self.cat.ids(side)))
            self.assertEqual(self.cat.split['counts'][side],{
                'pairs':len(self.cat.ids(side)),'families':len(self.cat.split['families'][side])})
        for category,balance in self.cat.split['category_balance'].items():
            for side in ('dev','holdout'):
                self.assertEqual(balance[side],sum(self.cat.metadata(p)['category']==category for p in self.cat.ids(side)))
            self.assertEqual(balance['total'],balance['dev']+balance['holdout'])
    def test_balance_depends_only_on_family_counts_and_salt(self):
        rows=list(self.cat.rows.values());salt=(ROOT/'split_salt.txt').read_text().strip()
        changed=[{**r,'category':'ignored','outcome':'ignored'} for r in rows]
        self.assertEqual(split_families(rows,salt)['families'],split_families(changed,salt)['families'])
    @staticmethod
    def synthetic(sizes, domains=None):
        return [{'pair_id':f'{f}:{i}', 'template_family':str(f), 'category':'ignored',
                 'domain':(domains or {}).get(f,'shared')}
                for f,size in enumerate(sizes) for i in range(size)]

    @staticmethod
    def objective(rows, chosen):
        counts=Counter(r['template_family'] for r in rows)
        total=sum(counts[f] for f in chosen)
        largest=max((counts[f] for f in chosen),default=0)
        return (max(0,10-len(chosen)),
                max(Fraction(0),Fraction(largest,total)-Fraction(1,4)) if total else Fraction(0),
                max(200-total,0,total-300),abs(total-250),total,largest)

    def test_exact_search_matches_exhaustive_subsets(self):
        # Covers feasible target/band choices and each fallback priority. Compare
        # independent exhaustive subsets, including domain retention, to the DP.
        for sizes in ([25]*12, [400]+[1]*9, [60]*4+[1]*5, [110,65,30,20,15,10,5,4,3,2,1,1]):
            rows=self.synthetic(sizes,{i:('left' if i%2 else 'right') for i in range(len(sizes))})
            families=sorted({r['template_family'] for r in rows})
            domains=defaultdict(set)
            for r in rows:domains[r['domain']].add(r['template_family'])
            best=None
            for bits in itertools.product((False,True),repeat=len(families)):
                chosen={f for f,yes in zip(families,bits) if yes}
                if any(len(fs)>=3 and fs<=chosen for fs in domains.values()):continue
                score=self.objective(rows,chosen)
                if best is None or score<best:best=score
            actual=split_families(rows,'fixed')
            self.assertEqual(self.objective(rows,actual['families']['holdout']),best)

    def test_feasible_exact_target(self):
        result=split_families(self.synthetic([25]*12),'fixed')
        self.assertEqual(result['counts']['holdout'],{'families':10,'pairs':250})
        self.assertTrue(result['selection']['all_constraints_satisfied'])
        self.assertFalse(result['selection']['fallback_used'])
        self.assertEqual(result['selection']['failed_constraints'],[])

    def test_infeasible_family_and_share_priorities(self):
        result=split_families(self.synthetic([400]+[1]*9,{i:str(i) for i in range(10)}),'fixed')
        # Ten families wins over nine even though it forces a share violation.
        self.assertEqual(result['counts']['holdout']['families'],10)
        self.assertEqual(result['selection']['failed_constraints'],
                         ['maximum_holdout_family_share','holdout_pair_band'])
        result=split_families(self.synthetic([763]),'fixed')
        self.assertEqual(result['selection']['family_shortfall'],9)
        self.assertEqual(result['selection']['failed_constraints'],
                         ['minimum_holdout_families','maximum_holdout_family_share','holdout_pair_band'])

    def test_domain_retention_and_multidomain_families(self):
        rows=self.synthetic([25]*12,{i:str(i//3) for i in range(12)})
        # Add a second observed domain to a family: dev witnesses must use all
        # observed labels rather than one arbitrary representative per family.
        rows[0]['domain']='1'
        result=split_families(rows,'fixed')
        for d, balance in result['source_domain_balance'].items():
            if balance['dev_retention_required']:self.assertGreaterEqual(balance['dev_families'],1,d)
        for balance in self.cat.split['source_domain_balance'].values():
            if balance['dev_retention_required']:self.assertGreaterEqual(balance['dev_families'],1)

    def test_catalog_infeasibility_certificate(self):
        feasibility=self.cat.split['feasibility']
        self.assertEqual(feasibility['band_compatible_pair_upper_bound'],194)
        self.assertEqual(feasibility['domain_retained_band_compatible_pair_upper_bound'],191)
        self.assertLess(feasibility['band_compatible_pair_upper_bound'],200)
        self.assertTrue(self.cat.split['selection']['fallback_used'])
        self.assertEqual(self.cat.split['selection']['largest_holdout_family_pairs'],20)

    def test_snapshot_and_variant_hashes(self):
        # All files are hashed; holdout contents are never sent into any lesson workflow.
        for row in self.cat.rows.values():
            path=ROOT/row['case_path']
            self.assertEqual(filehash(path),row['hashes']['case_sha256'])
            case=read(path)
            self.assertEqual(digest(case['mechanism']['variants'][0]),row['hashes']['act_sha256'])
            self.assertEqual(digest(case['mechanism']['variants'][1]),row['hashes']['hold_sha256'])
    def test_holdout_locked_before_read(self):
        with patch('runner.catalog.filehash',side_effect=AssertionError('read')):
            with self.assertRaises(PermissionError): self.cat.load(self.cat.ids('holdout')[0],'holdout')
    def test_holdout_cannot_be_loaded_as_dev(self):
        with self.assertRaises(ValueError): self.cat.load(self.cat.ids('holdout')[0],'dev')
    def test_runtime_categories_present(self):
        categories={r['category'] for r in self.cat.rows.values()}
        self.assertTrue({'emergent_risk_discovery','conflicting_evidence','critical_tool_failure'}<=categories)
    def test_singleton_sibling_is_explicit(self):
        counts={f:sum(r['template_family']==f for r in self.cat.rows.values()) for f in self.cat.split['families']['dev']}
        p=next(p for p in self.cat.ids('dev') if counts[self.cat.metadata(p)['template_family']]==1)
        self.assertIsNone(self.cat.sibling(p))
    def test_sibling_same_family_dev(self):
        p=next(p for p in self.cat.ids('dev') if self.cat.sibling(p))
        s=self.cat.sibling(p)
        self.assertNotEqual(p,s);self.assertIn(s,self.cat.ids('dev'))
        self.assertEqual(self.cat.metadata(p)['template_family'],self.cat.metadata(s)['template_family'])
    def test_native_all_variants_admitted(self):
        # Offline compatibility for every case, including holdout; no model or lessons involved.
        for row in self.cat.rows.values():
            case=read(ROOT/row['case_path'])
            for side in ('act','hold'):
                cell=build(case,side,17,16)
                self.assertTrue(cell.solo);self.assertEqual(cell.delegation_budget,0)
                self.assertTrue(cell.instance.goal_text)
                self.assertIn(cell.instance.goal_text,cell.task_text())
