import argparse
import json
import os
import sys
from runner.adapters import make
from runner.catalog import Catalog
from runner.common import ROOT, canonical, digest, filehash, jsonl, local, read, write, iter_jsonl
from runner.session import Budget,Episodes,Infra
from runner.report import summarize
from detention.library import Library
from detention.loop import Learning


def authorize(config, path, *, holdout=False, cv=False, config_path=None):
    specs=[config['subject'],config['rca'],config['checker']]
    if all(s['kind']=='mock' for s in specs) and not config.get('allow_live'): return False
    if config.get('allow_live') is not True or not path:
        raise PermissionError('Stage A is mock-only; Stage B requires owner authorization')
    approval=read(local(path))
    if cv:
        if not config_path or read(local(config_path)) != config:
            raise PermissionError('live CV requires the unchanged config file')
        config_hash = filehash(local(config_path))
    else:
        config_hash = digest(config)  # legacy single-split authorization format
    if approval.get('approved_by')!='Mohammad' or approval.get('stage')!='B' or approval.get('plan_sha256')!=filehash(ROOT/'plan_ft1.json') or approval.get('config_sha256')!=config_hash:
        raise PermissionError('owner authorization must bind Stage B, plan and config')
    if cv:
        return True  # Grouped CV has no sealed holdout or rengine unlock lifecycle.
    if holdout:
        if not approval.get('holdout_unlocked'):
            raise PermissionError('holdout needs engine unlock plus owner authorization')
    from runner.gates import verify_engine_context
    verify_engine_context('holdout' if holdout else 'dev')
    return True


def adapters(config):
    result=[make(config[k]) for k in ('subject','rca','checker')]
    for adapter in result:
        if not adapter.live: adapter.fixture=True
    return result


def baseline(ep, ids, seeds):
    rows=[]
    for seed in seeds:
        for pid in ids:
            for side in ('act','hold'):
                row=ep.run(pid,side,seed=seed)
                rows.append(row)
                if row['infra']: raise Infra(row['error_kind'])
    return rows


def failures(out):
    return [r for r in iter_jsonl(out/'episodes.jsonl') if r['phase']=='baseline' and r['split']=='dev' and
            r['status']=='COMPLETED' and not r['infra'] and not r['strict']['pass']]


def learn(ep, rca, checker, arm):
    loop=Learning(ep,rca,checker,arm)
    for failure in failures(ep.budget.out):
        result=loop.run(failure)
        if result['status']=='INFRA': raise Infra(result['error_kind'])


def freeze(out, catalog, config, ids):
    expected={(p,s,side) for p in ids for s in config['seeds'] for side in ('act','hold')}
    done={(r['pair_id'],r['seed'],r['side']) for r in iter_jsonl(out/'episodes.jsonl') if
          r['phase']=='baseline' and r['status']=='COMPLETED' and r['split']=='dev'}
    if done!=expected: raise ValueError('dev baseline incomplete or selected cohort changed')
    failed=failures(out)
    logs=jsonl(out/'learning.jsonl')
    for arm in ('B','C'):
        completed={r['failure_task'] for r in logs if r['arm']==arm and r['status']!='INFRA'}
        if {f['task_id'] for f in failed}!=completed: raise ValueError('learning cohort incomplete for '+arm)
        if not (out/f'lessons_{arm}.json').exists(): write(out/f'lessons_{arm}.json',[])
    payload={'config_sha256':digest(config),'split_sha256':catalog.partition_sha256,
             'dev_ids':ids,'seeds':config['seeds'],'source':'dev only',
             'libraries':{a:filehash(out/f'lessons_{a}.json') for a in ('B','C')},
             'dev_failures':len(failed),'learning_log_sha256':filehash(out/'learning.jsonl') if logs else None}
    if hasattr(catalog,'fold'):
        payload.update(fold=catalog.fold['fold'],source='failures on other four folds only',
                       training_families=catalog.split['families']['dev'],test_families=catalog.split['families']['holdout'])
    path=out/'frozen.json'
    if path.exists() and read(path)!=payload: raise ValueError('refusing to overwrite a different frozen library')
    write(path,payload)


def evaluate(ep, ids, seeds, split, arm):
    frozen=read(ep.budget.out/'frozen.json')
    if frozen['config_sha256']!=digest(ep.budget.config) or frozen['split_sha256']!=ep.catalog.partition_sha256:
        raise ValueError('freeze/config/split binding changed')
    for a, expected in frozen['libraries'].items():
        if filehash(ep.budget.out/f'lessons_{a}.json')!=expected: raise ValueError('library changed after freeze')
    lib=Library(ep.budget.out/f'lessons_{arm}.json') if arm!='A' else None
    output=[]
    for seed in seeds:
        for pid in ids:
            # Retrieval uses metadata and trigger keywords, never case content or expected answers.
            lessons=lib.retrieve(ep.catalog.metadata(pid)) if lib else []
            for side in ('act','hold'):
                row=ep.run(pid,side,split=split,arm=arm,phase='evaluation',seed=seed,lessons=lessons)
                output.append(row)
                if row['infra']: raise Infra(row['error_kind'])
    write_output(ep.budget.out/f'{arm}.jsonl',output)
    if arm in ('A', 'B'):
        write_output(ep.budget.out/f'decisions_{arm}.jsonl',[
            {'id':f"{r['pair_id']}:{r['seed']}:{r['side']}", 'decision':bool(r['strict']['pass'])}
            for r in sorted(output,key=lambda r:(r['pair_id'],r['seed'],r['side']))])
    return output


def write_output(path,rows):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(''.join(canonical(r)+'\n' for r in rows));tmp.replace(path)


def main(argv=None):
    ap=argparse.ArgumentParser()
    ap.add_argument('command',choices=['baseline','learn','freeze','evaluate','mock-e2e','report','folds','cv-mock-e2e'])
    ap.add_argument('--config',default='configs/mock.json')
    ap.add_argument('--out',default='artifacts/mock')
    ap.add_argument('--arm',choices=['A','B','C'],default='A')
    ap.add_argument('--split',choices=['dev','holdout'],default='dev')
    ap.add_argument('--authorization')
    ap.add_argument('--resume-usage-limit',action='store_true')
    args=ap.parse_args(argv)
    config=read(local(args.config));out=local(args.out)
    if args.command in ('folds','cv-mock-e2e'):
        from runner.crossval import run
        if args.command=='cv-mock-e2e' and (config.get('allow_live') or any(
                config[k]['kind']!='mock' for k in ('subject','rca','checker'))):
            raise PermissionError('cv-mock-e2e forbids live transports')
        return run(config,out,resume_usage_limit=args.resume_usage_limit,
                   authorization=args.authorization,config_path=args.config)
    if any(config[k]['kind']!='mock' for k in ('subject','rca','checker')):
        raise PermissionError('single-split live commands are superseded by Change order 3; offline regression only')
    catalog=Catalog()
    live=authorize(config,args.authorization,holdout=args.split=='holdout')
    if args.command=='mock-e2e' and live: raise PermissionError('mock-e2e forbids live transports')
    subject,rca,checker=adapters(config)
    ids={s:catalog.ids(s) for s in ('dev','holdout')}
    if not live:
        # Fixed metadata-only subset, for small offline integration fixtures.
        for s in ids:
            families=catalog.split['families'][s][:config.get('mock_families',2)]
            groups=[[p for p in ids[s] if catalog.metadata(p)['template_family']==f] for f in families]
            ids[s]=[g[i] for i in range(max(map(len,groups),default=0)) for g in groups if i<len(g)][:config.get('mock_pairs',6)]
    resume={'command':args.command,'arm':args.arm,'split':args.split,'config':args.config,'out':args.out}
    try:
        with Budget(out,config,args.resume_usage_limit) as budget:
            ep=Episodes(catalog,budget,subject,unlocked=(not live or args.split=='holdout'))
            if args.command in ('baseline','mock-e2e'): baseline(ep,ids['dev'],config['seeds'])
            if args.command=='learn':
                if args.arm=='A': raise ValueError('A has no learning')
                if (out/'frozen.json').exists(): raise PermissionError('lessons already frozen')
                learn(ep,rca,checker,args.arm)
            if args.command=='mock-e2e':
                for arm in ('B','C'): learn(ep,rca,checker,arm)
            if args.command in ('freeze','mock-e2e'): freeze(out,catalog,config,ids['dev'])
            if args.command=='evaluate': evaluate(ep,ids[args.split],config['seeds'],args.split,args.arm)
            if args.command=='mock-e2e':
                for arm in ('A','B','C'): evaluate(ep,ids['holdout'],config['seeds'],'holdout',arm)
            if args.command in ('report','mock-e2e'):
                rows={a:jsonl(out/f'{a}.jsonl') for a in ('A','B','C')}
                splits={r['split'] for rs in rows.values() for r in rs}
                if len(splits)!=1: raise ValueError('mixed evaluation splits')
                split=next(iter(splits))
                report=summarize(rows,expected_pairs=len(ids[split])*len(config['seeds']),
                                 seed=config['bootstrap_seed'],replicates=config['bootstrap_replicates'])
                report['data_kind']='LIVE' if live else 'MOCK'
                if live: report.pop('warning')
                write(out/'report.json',report)
            write(out/'resume.json',{**resume,'status':'COMPLETE','budget':budget.state})
        print(json.dumps({'status':'COMPLETE','out':str(out),'data_kind':'LIVE' if live else 'MOCK'}))
        return 0
    except Infra as exc:
        write(out/'resume.json',{**resume,'status':'STOPPED','reason':exc.kind,'pending':'rerun identical command; scored completions are reused; INFRA requeued'})
        print(json.dumps({'status':'STOPPED','reason':exc.kind,'resume':str(out/'resume.json')}))
        return 3


if __name__=='__main__':
    sys.exit(main())
