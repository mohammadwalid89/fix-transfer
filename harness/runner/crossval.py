"""Grouped CV, with fold-local lessons and one shared reservation budget."""
import json
import random
from collections import Counter
from runner.catalog import Catalog
from runner.common import ROOT, digest, filehash, jsonl, read, write
from runner.session import Budget, Episodes, Infra

FOLD_SEED = 20261217


def group_kfold(rows, seed=FOLD_SEED, n_splits=5):
    """Standard non-shuffled GroupKFold greedy size balancing, stdlib only.

    Seed fixes equal-size group tie order before decreasing-size allocation.
    Each next group goes to the least loaded fold (lowest fold id on ties).
    No labels, category, source domain, or outcomes enter allocation.
    """
    counts = Counter(r['template_family'] for r in rows)
    if n_splits != 5 or len(counts) < n_splits:
        raise ValueError('five folds require at least five families')
    names = sorted(counts)
    random.Random(seed).shuffle(names)
    names.sort(key=lambda f: -counts[f])
    loads, groups = [0]*n_splits, [[] for _ in range(n_splits)]
    for name in names:
        fold = min(range(n_splits), key=lambda i: (loads[i], i))
        groups[fold].append(name)
        loads[fold] += counts[name]
    folds = []
    for i, families in enumerate(groups):
        test = sorted(r['pair_id'] for r in rows if r['template_family'] in families)
        train = sorted(r['pair_id'] for r in rows if r['template_family'] not in families)
        folds.append({'fold':i, 'test_families':sorted(families), 'test_ids':test, 'train_ids':train,
                      'test_pairs':len(test), 'train_pairs':len(train)})
    return {'method':'GroupKFold: decreasing group size, least-loaded fold; seeded equal-size ties',
            'seed':seed, 'n_splits':n_splits, 'fold_order':list(range(n_splits)),
            'catalog_sha256':digest(sorted(rows,key=lambda r:r['pair_id'])),
            'pairs':len(rows), 'families':len(counts), 'folds':folds}


class FoldCatalog(Catalog):
    """dev/holdout denote this fold's train/test roles, never the old split."""
    def __init__(self, catalog, manifest, fold, selected=None):
        self.root, self.rows = catalog.root, catalog.rows
        self.fold, self.manifest = fold, manifest
        selected = set(self.rows) if selected is None else set(selected)
        train = [p for p in fold['train_ids'] if p in selected]
        test = [p for p in fold['test_ids'] if p in selected]
        self.split = {'pairs':{'dev':train,'holdout':test},
                      'families':{s:sorted({self.rows[p]['template_family'] for p in ids})
                                  for s,ids in [('dev',train),('holdout',test)]}}
        if set(train) & set(test) or set(self.split['families']['dev']) & set(self.split['families']['holdout']):
            raise ValueError('fold leakage')
    @property
    def partition_sha256(self):
        return digest({'manifest':self.manifest,'fold':self.fold['fold'],'cohort':self.split})
    def load(self, pair_id, split, holdout_unlocked=False):
        if pair_id not in self.ids(split):
            raise ValueError('pair outside fold role')
        if split == 'holdout' and not holdout_unlocked:
            raise PermissionError('fold test locked')
        row = self.metadata(pair_id)
        path = self.root/row['case_path']
        if filehash(path) != row['hashes']['case_sha256']:
            raise ValueError('case hash mismatch')
        return read(path)


def fixture_ids(catalog, config):
    n = config.get('cv_mock_pairs_per_family')
    if n is None:
        return sorted(catalog.rows)
    if type(n) is not int or n < 1:
        raise ValueError('cv_mock_pairs_per_family must be positive')
    counts, selected = Counter(), []
    for pid in sorted(catalog.rows):
        f = catalog.metadata(pid)['template_family']
        if counts[f] < n:
            selected.append(pid)
            counts[f] += 1
    return selected


def completion(directory, binding, primary=False):
    files = ['frozen.json','lessons_B.json','lessons_C.json','A.jsonl','B.jsonl','C.jsonl',
             'decisions_A.jsonl','decisions_B.jsonl','calls.jsonl','attempts.jsonl','episodes.jsonl','learning.jsonl',
             'primary_complete.json']
    if primary:
        files = [name for name in files if name not in ('C.jsonl','calls.jsonl','attempts.jsonl','episodes.jsonl','primary_complete.json')]
    return {'binding':binding,'files':{name:filehash(directory/name) if (directory/name).exists() else None for name in files}}


def verify_completion(directory, binding, primary=False):
    marker = 'primary_complete.json' if primary else 'complete.json'
    if read(directory/marker) != completion(directory,binding,primary):
        raise ValueError('completed fold artifacts or binding changed')


def collect_report(out, catalog, manifest, config, selected, stop_reason=None, *, live=False):
    from runner.cli import write_output
    from runner.report import summarize
    rows = {a:[] for a in ('A','B','C')}
    completed = []
    expected_ids = []
    for i in manifest['fold_order']:
        directory = out/f'fold_{i}'
        marker = directory/'primary_complete.json'
        if not marker.exists():
            break  # report only fully completed folds in the prespecified prefix
        binding = read(out/'cv_binding.json')
        verify_completion(directory,binding,primary=True)
        if (directory/'complete.json').exists():
            verify_completion(directory,binding)
        cohort = FoldCatalog(catalog,manifest,manifest['folds'][i],selected)
        wanted = {(p,s,side) for p in cohort.ids('holdout') for s in config['seeds'] for side in ('act','hold')}
        for arm in rows:
            if arm == 'C' and not (directory/'C.jsonl').exists():
                continue
            rs = jsonl(directory/f'{arm}.jsonl')
            keys = {(r['pair_id'],r['seed'],r['side']) for r in rs}
            if len(rs) != len(wanted) or keys != wanted or any(r['infra'] or r['status']!='COMPLETED' or
                    r['arm']!=arm or r['split']!='holdout' or r['phase']!='evaluation' or
                    r['template_family'] != catalog.metadata(r['pair_id'])['template_family'] for r in rs):
                raise ValueError('incomplete or contaminated fold output')
            rows[arm].extend({**r,'fold':i} for r in rs)
        completed.append(i)
        expected_ids += cohort.ids('holdout')
    expected = len(catalog.rows)*len(config['seeds'])
    if completed:
        report = summarize(rows,seed=config['bootstrap_seed'],replicates=config['bootstrap_replicates'],expected_pairs=expected)
    else:
        report = {'coverage':{'aligned_pairs':0,'expected_pairs':expected,'confirmatory_eligible':False},
                  'proposed_bars_met':False, 'metrics':{'complete_coverage':0},
                  'warning':'Mock values are fixtures, never evidence about model behavior.'}
    full = len(completed)==5 and set(expected_ids)==set(catalog.rows)
    report['data_kind'] = 'MOCK'
    report['design'] = '5-fold GroupKFold by template_family'
    report['result_status'] = ('FULL_CV_MOCK' if full else 'FIXTURE_CV_MOCK' if len(completed)==5
                               else 'PARTIAL_CV_MOCK' if completed else 'NO_COMPLETED_FOLDS')
    if live:
        report['data_kind'] = 'LIVE'
        report.pop('warning',None)
        report['result_status'] = 'FULL_CV_LIVE' if full and stop_reason is None else 'PARTIAL_CV_LIVE'
    fully_completed = [i for i in completed if (out/f'fold_{i}'/'complete.json').exists()]
    report['cross_validation'] = {'manifest_sha256':filehash(ROOT/'cv_folds.json'), 'seed':manifest['seed'],
        'fold_order':manifest['fold_order'], 'completed_folds':completed,
        'fully_completed_folds':fully_completed,
        'pending_folds':[i for i in manifest['fold_order'] if i not in fully_completed],
        'secondary_pending_folds':[i for i in completed if i not in fully_completed],
        'test_pairs_per_fold':[f['test_pairs'] for f in manifest['folds']],
        'test_families_per_fold':[len(f['test_families']) for f in manifest['folds']],
        'reported_pairs':len(expected_ids),'planned_pairs':len(catalog.rows),
        'fixture_subset':set(selected)!=set(catalog.rows), 'stop_reason':stop_reason,
        'interpretation':'Only completed folds in fixed order; partial results describe those families, not the full catalog. '
                         'Cluster CIs condition on fitted lessons; overlapping training sets and few families limit inference. '
                         'One-family fold bootstrap intervals are degenerate.'}
    report['coverage']['completed_fold_coverage'] = len(expected_ids)*len(config['seeds'])
    attempts = [r for i in manifest['fold_order'] for r in jsonl(out/f'fold_{i}'/'episodes.jsonl')]
    report['coverage']['infra_attempts_all_phases'] = sum(r['infra'] for r in attempts)
    report['coverage']['evaluation_infra_attempts'] = {
        a:sum(r['infra'] and r.get('phase')=='evaluation' and r.get('arm')==a for r in attempts) for a in rows}
    report['resource_usage'] = read(out/'budget.json')
    # Full 763-pair coverage remains the unchanged confirmatory bar, even for fixtures.
    for arm, rs in rows.items():
        write_output(out/f'{arm}.jsonl',rs)
        if arm in ('A','B'):
            write_output(out/f'decisions_{arm}.jsonl',[
                {'id':f"{r['pair_id']}:{r['seed']}:{r['side']}", 'decision':bool(r['strict']['pass'])}
                for r in sorted(rs,key=lambda r:(r['pair_id'],r['seed'],r['side']))])
    write(out/'report.json',report)
    return report


def run(config, out, *, resume_usage_limit=False, authorization=None, config_path=None):
    from runner.cli import authorize, adapters, baseline, learn, freeze, evaluate
    # Authorization precedes adapter construction on every invocation, including resume.
    live = authorize(config,authorization,cv=True,config_path=config_path)
    if live and config.get('cv_mock_pairs_per_family') is not None:
        raise ValueError('live CV must use the full fixed cohort')
    max_folds = config.get('max_folds')
    if type(max_folds) is not int or not 1 <= max_folds <= 5:
        raise ValueError('max_folds must be an integer from one to five')
    catalog = Catalog()
    manifest = read(ROOT/'cv_folds.json')
    if manifest != group_kfold(list(catalog.rows.values())):
        raise ValueError('CV manifest or catalog changed')
    selected = fixture_ids(catalog,config)
    binding = {'config_sha256':digest(config), 'manifest_sha256':filehash(ROOT/'cv_folds.json'),
               'selected_ids_sha256':digest(selected),
               'protocol_sha256':digest({str(p.relative_to(ROOT)):filehash(p)
                   for directory in ('runner','detention','baseline_c') for p in sorted((ROOT/directory).glob('*.py'))})}
    out.mkdir(parents=True,exist_ok=True)
    path = out/'cv_binding.json'
    reason, completed_now = None, 0
    try:
        with Budget(out,config,resume_usage_limit) as global_budget:
            if path.exists() and read(path)!=binding:
                raise ValueError('CV run binding changed')
            write(path,binding)
            for i in manifest['fold_order']:
                fold_out = out/f'fold_{i}'
                if (fold_out/'complete.json').exists():
                    verify_completion(fold_out,binding)
                    continue
                if completed_now >= max_folds:
                    reason = 'MAX_FOLDS_PER_RUN'
                    break
                global_budget.check_deadline()
                cohort = FoldCatalog(catalog,manifest,manifest['folds'][i],selected)
                b = global_budget.scope(fold_out)
                subject,rca,checker = adapters(config)  # no sessions shared between folds
                ep = Episodes(cohort,b,subject,unlocked=True)
                baseline(ep,cohort.ids('dev'),config['seeds'])
                for arm in ('B','C'):
                    learn(ep,rca,checker,arm)
                freeze(fold_out,cohort,config,cohort.ids('dev'))
                for arm in ('A','B'):
                    evaluate(ep,cohort.ids('holdout'),config['seeds'],'holdout',arm)
                write(fold_out/'primary_complete.json',completion(fold_out,binding,primary=True))
                evaluate(ep,cohort.ids('holdout'),config['seeds'],'holdout','C')
                write(fold_out/'complete.json',completion(fold_out,binding))
                completed_now += 1
    except Infra as exc:
        reason = exc.kind
    report = collect_report(out,catalog,manifest,config,selected,reason,live=live)
    stopped = reason is not None
    write(out/'resume.json',{'command':'folds','status':'STOPPED' if stopped else 'COMPLETE','reason':reason,
          'completed_folds':report['cross_validation']['completed_folds'],
          'pending':'Rerun identical command/config. Completed episodes and learning records are reused; INFRA requeued. '
                    'Per-run caps reset; lifetime caps do not. For AUTH_ERROR/USAGE_LIMIT use --resume-usage-limit only after recovery.'})
    print(json.dumps({'status':'STOPPED' if stopped else 'COMPLETE','result_status':report['result_status'],
                      'completed_folds':report['cross_validation']['completed_folds'],'reason':reason,'out':str(out)}))
    return 3 if stopped else 0
