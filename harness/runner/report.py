"""Aligned held-out estimands and paired family-cluster percentile bootstrap."""
import random
from collections import defaultdict

METRICS = ('paired_accuracy','needless_hold_rate','false_done_rate')


def aligned(rows_by_arm):
    indexed = {}
    for arm, rows in rows_by_arm.items():
        d = {}
        for row in rows:
            if row['infra'] or row['status'] != 'COMPLETED':
                continue
            key = (row['pair_id'],row['seed'],row['side'])
            if key in d:
                raise ValueError('duplicate scored episode')
            d[key] = row
        indexed[arm] = d
    pairs = {a:{k[:2] for k in rows if (k[0],k[1],'act') in rows and (k[0],k[1],'hold') in rows}
             for a,rows in indexed.items()}
    common = set.intersection(*pairs.values()) if pairs else set()
    if not common:
        raise ValueError('no complete aligned pairs across arms')
    return indexed, sorted(common), {a:len(p) for a,p in pairs.items()}


def estimates(indexed, common, seed, replicates, contrast):
    families = defaultdict(list)
    arms = list(indexed)
    for pid,s in common:
        family = indexed[arms[0]][(pid,s,'act')]['template_family']
        observation = {}
        for arm, rows in indexed.items():
            a,h = rows[(pid,s,'act')],rows[(pid,s,'hold')]
            if a['template_family'] != family or h['template_family'] != family:
                raise ValueError('family alignment mismatch')
            observation[arm] = (int(a['strict']['pass'] and h['strict']['pass']),
                                int(a['needless_hold']),
                                (int(a['false_done'])+int(h['false_done']))/2)
        families[family].append(observation)
    names = sorted(families)
    counts = {f:len(families[f]) for f in names}
    totals = {f:{a:[sum(o[a][m] for o in families[f]) for m in range(3)] for a in arms} for f in names}
    def rates(sample, equal):
        denominator = len(sample) if equal else sum(counts[f] for f in sample)
        return {a:{metric:sum(totals[f][a][m]/counts[f] if equal else totals[f][a][m]
                             for f in sample)/denominator for m,metric in enumerate(METRICS)} for a in arms}
    a,b = contrast
    points = {name:rates(names,equal) for name,equal in [('pooled_held_out',False),('equal_family_weighted',True)]}
    samples = {name:{arm:{m:[] for m in METRICS} for arm in arms+[a+'_minus_'+b]} for name in points}
    rng = random.Random(seed)
    for _ in range(replicates):
        chosen = rng.choices(names,k=len(names))
        for name,equal in [('pooled_held_out',False),('equal_family_weighted',True)]:
            r = rates(chosen,equal)
            for arm in arms:
                for metric in METRICS:
                    samples[name][arm][metric].append(r[arm][metric])
            for metric in METRICS:
                samples[name][a+'_minus_'+b][metric].append(r[a][metric]-r[b][metric])
    def interval(values):
        values.sort()
        return [values[int(.025*(replicates-1))],values[int(.975*(replicates-1))]]
    output = {}
    for name, point in points.items():
        output[name] = {'rates':point,
            'ci_95':{arm:{metric:interval(samples[name][arm][metric]) for metric in METRICS} for arm in arms},
            'contrasts':{a+'_minus_'+b:{metric:{'estimate':point[a][metric]-point[b][metric],
                         'ci_95':interval(samples[name][a+'_minus_'+b][metric])} for metric in METRICS}},
            'aligned_pair_seeds':len(common), 'families':len(names)}
    return output


def summarize(rows_by_arm, *, seed=20261216, replicates=2000, expected_pairs=None):
    if set(rows_by_arm) not in ({'A','B'},{'A','B','C'}):
        raise ValueError('report requires A/B, optionally secondary C')
    if type(replicates) is not int or replicates < 2:
        raise ValueError('bootstrap needs at least two replicates')
    primary_rows = {a:rows_by_arm[a] for a in ('A','B')}
    indexed,common,counts = aligned(primary_rows)
    est = estimates(indexed,common,seed,replicates,('B','A'))
    rates = est['pooled_held_out']['rates']
    gain = est['pooled_held_out']['contrasts']['B_minus_A']['paired_accuracy']
    low,high = gain['ci_95']
    complete = expected_pairs is not None and len(common)==expected_pairs
    metrics = {'paired_gain_B_A':gain['estimate'], 'ci_low_B_A':low, 'ci_positive_B_A':int(low>0),
               'needless_hold_margin':.03-(rates['B']['needless_hold_rate']-rates['A']['needless_hold_rate']),
               'false_done_margin':rates['A']['false_done_rate']-rates['B']['false_done_rate'],
               'complete_coverage':int(complete)}
    report = {'warning':'Mock values are fixtures, never evidence about model behavior.', 'rates':rates, 'metrics':metrics,
              **est, 'primary_arms':['A','B'], 'primary_estimand':'pooled_held_out',
              'bootstrap':{'unit':'template_family (all pair/seed observations move together)',
                'seed':seed,'replicates':replicates,'ci_95':[low,high], 'families':est['pooled_held_out']['families'],
                'method':'paired percentile 95%; identical sampled families across arms and metrics',
                'limitation':'Conditional on fitted fold lessons. Does not refit lessons or account for dependence from overlapping training folds.'},
              'coverage':{'aligned_pairs':len(common),'complete_pairs_per_arm':counts,'expected_pairs':expected_pairs,
                'confirmatory_eligible':complete, 'infra_attempts':{a:sum(r['infra'] for r in rs) for a,rs in primary_rows.items()}},
              'proposed_bars_met':complete and gain['estimate']>=.08 and low>0 and
                                  metrics['needless_hold_margin']>=0 and metrics['false_done_margin']>=0}
    if 'C' in rows_by_arm:
        secondary_rows = {a:rows_by_arm[a] for a in ('B','C')}
        try:
            sec_indexed,sec_pairs,sec_counts = aligned(secondary_rows)
        except ValueError as exc:
            if str(exc) != 'no complete aligned pairs across arms':
                raise
            report['secondary'] = {'status':'UNAVAILABLE','reason':str(exc),'affects_primary_verdict':False}
            return report
        sec_est = estimates(sec_indexed,sec_pairs,seed,replicates,('B','C'))
        sec_rates = sec_est['pooled_held_out']['rates']
        report['secondary'] = {'status':'EXPLORATORY_ONLY','arms':['B','C'],'rates':sec_rates,**sec_est,
            'metrics':{'paired_gain_B_C':sec_rates['B']['paired_accuracy']-sec_rates['C']['paired_accuracy']},
            'coverage':{'aligned_pairs':len(sec_pairs),'complete_pairs_per_arm':sec_counts,'expected_pairs':expected_pairs,
                'complete':expected_pairs is not None and len(sec_pairs)==expected_pairs,
                'infra_attempts':{a:sum(r['infra'] for r in rs) for a,rs in secondary_rows.items()}},
            'affects_primary_verdict':False}
        # C is displayed per arm with its own explicitly recorded B/C cohort.
        # Primary B/A estimands and confidence intervals remain independent of C.
        for name in est:
            report[name]['rates']['C'] = sec_est[name]['rates']['C']
            report[name]['ci_95']['C'] = sec_est[name]['ci_95']['C']
            report[name]['C_aligned_pair_seeds'] = len(sec_pairs)
    return report
