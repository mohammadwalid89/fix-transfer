"""Read-only checks of rengine's approved plan and active run; never acquire its parent lock."""
import sys
from runner.common import ROOT,ENGINE,filehash,read


def engine_state():
    expected=read(ROOT/'inputs.lock.json')['files'][str(ENGINE/'rengine/engine.py')]
    if filehash(ENGINE/'rengine/engine.py')!=expected: raise PermissionError('engine source changed')
    if str(ENGINE) not in sys.path: sys.path.insert(0,str(ENGINE))
    from rengine.engine import Engine
    return Engine(ROOT)


def verify_engine_context(split):
    engine=engine_state()
    proposed=read(ROOT/'plan_ft1.json')
    plan,sha=engine._approved(proposed['id'])
    if plan!=proposed: raise PermissionError('registered and proposed plans differ')
    engine._holdout_gate(proposed['id'])
    events=engine._events(proposed['id'])
    starts=[r for r in events if r['event']=='RUN_START']
    if not starts: raise PermissionError('live calls require an active rengine run')
    current=starts[-1]
    if current['split']!=split or current['plan_sha256']!=sha or any(r['event']=='RUN_END' and r['run_id']==current['run_id'] for r in events):
        raise PermissionError('live command must match the active engine split/run')
    if split=='holdout':
        seal=engine._sealed(proposed['id'])
        if not seal or seal['directory']!=str(ROOT/'cases/holdout') or not any(
            r['event']=='UNLOCK' and r.get('by')=='Mohammad' and r.get('seal_hash')==seal['hash'] for r in events):
            raise PermissionError('owner engine unlock is missing')
    return current
