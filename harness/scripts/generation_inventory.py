"""Offline metadata inventory. This is NOT an AbstainGen replacement."""
import argparse
import ast
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from runner.common import ROOT, filehash, local, write

p=argparse.ArgumentParser();p.add_argument('--out',default='cases/generation_inventory.json');args=p.parse_args()
source=Path('/srv/projects/portfolio-builds/ad-datasets/agentabstain')
data=source.parent/'agentabstain-data'
registry=source/'abstention_factory/runtime/registry.py'
module=ast.parse(registry.read_text())
environments=[]
for node in module.body:
    if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='ENVIRONMENT_REGISTRY' for t in node.targets):
        environments=[ast.literal_eval(k) for k in node.value.keys]
counts={p.name:sum(1 for _ in p.glob('*/metadata.yaml')) for p in (data/'tasks').iterdir() if p.is_dir()}
write(local(args.out),{'generator_available':False,'new_pairs_expected':0,
    'reason':'Local README states that the AbstainGen generation pipeline is not released.',
    'categories':counts,'runtime_environments':environments,
    'readme_path':str(source/'README.md'),'readme_sha256':filehash(source/'README.md'),
    'registry_path':str(registry),'registry_sha256':filehash(registry)})
