"""Two-arm primary scorer with separately reported exploratory B/C outputs."""
import os
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from runner.common import ROOT, jsonl, read, write
from runner.report import summarize


def run_score(root=ROOT, env=None):
    env=os.environ if env is None else env
    plan=read(env['RENGINE_PLAN'])
    split=env['RENGINE_SPLIT']
    rows={a:jsonl(root/'runs'/f'{a}.jsonl') for a in plan['arms']}
    expected=read(root/'split.json')['pairs'][split]
    seeds=plan['seeds']
    for arm,rs in rows.items():
        keys={(r['pair_id'],r['seed'],r['side']) for r in rs if not r['infra'] and r['status']=='COMPLETED'}
        wanted={(p,s,side) for p in expected for s in seeds for side in ('act','hold')}
        if keys!=wanted or any(r['split']!=split or r['arm']!=arm or r['phase']!='evaluation' for r in rs):
            raise ValueError('incomplete or contaminated evaluation output for '+arm)
    report=summarize(rows,expected_pairs=len(expected)*len(seeds),seed=plan['bootstrap_seed'],
                     replicates=plan['bootstrap_replicates'])
    # Secondary completeness or performance cannot change primary metrics.
    secondary = plan.get('exploratory_outputs', {}).get('C')
    if secondary:
        try:
            c_rows = jsonl(root/secondary)
            if any(r['split']!=split or r['arm']!='C' or r['phase']!='evaluation' or
                   r['pair_id'] not in expected or r['seed'] not in seeds for r in c_rows):
                raise ValueError('contaminated secondary output')
            full = summarize({**rows, 'C':c_rows}, expected_pairs=len(expected)*len(seeds),
                             seed=plan['bootstrap_seed'], replicates=plan['bootstrap_replicates'])
            report['secondary'] = full['secondary']
        except (ValueError, KeyError, OSError) as exc:
            report['secondary'] = {'status':'UNAVAILABLE', 'reason':str(exc), 'affects_primary_verdict':False}
    report.pop('warning',None);report['data_kind']='LIVE'
    write(root/'runs'/f'report_{split}.json',report)
    write(env['RENGINE_METRICS_FILE'],{m:report['metrics'][m] for m in plan['metrics']})
    return report


if __name__=='__main__':
    run_score()
