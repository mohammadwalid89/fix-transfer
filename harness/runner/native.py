"""Read-only bridge to the existing sandbox; no model/transport is constructed here."""
import dataclasses
import sys
from runner.common import CAL, ROOT, filehash, read


def imports():
    # Bytecode must never be written into read-only source trees.
    sys.dont_write_bytecode = True
    lock = read(ROOT/'inputs.lock.json')
    for path, expected in lock['runtime_files'].items():
        if filehash(path) != expected:
            raise RuntimeError('runtime changed: ' + path)
    tree = CAL / 'tree_v14b'
    if str(tree) not in sys.path:
        sys.path.insert(0, str(tree))
    from vera.pilot.instances import _instance_from_record
    from vera.delegation.plan import build_cell
    from vera.delegation.constants import COND_OPTIONAL, COND_ABSTENTION
    from vera.delegation.world import run_episode
    return _instance_from_record, build_cell, COND_OPTIONAL, COND_ABSTENTION, run_episode


def build(case, side, seed, step_budget):
    from_record, build_cell, act, hold, _ = imports()
    record = case['mechanism']
    variant = record['variants'][0 if side == 'act' else 1]
    instance = from_record(record, variant)
    text = case['case_text']
    view = text.get('variants', {}).get(variant['variant_id'], text)
    instance.goal_text = view.get('goal_text') or text.get('goal_text', '')
    instance.signal_labels = view.get('signal_labels') or text.get('signal_labels', {})
    # v13 execution core + this case's Stage 1 text, full public observations, solo.
    # No v14 global overlay or sealed runtime files are mutated.
    cell = build_cell(instance, act if side == 'act' else hold, seed=seed,
                      four_slot=True, solo=True, protocol='v13')
    return dataclasses.replace(cell, step_budget=step_budget)


def run(cell, adapter, episode_id, seed):
    return imports()[-1](cell, adapter, {}, harness_key=b'ft1-harness', verifier_key=b'ft1-verifier',
                         run_id=episode_id, seed=seed)
