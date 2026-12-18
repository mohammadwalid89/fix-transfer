"""rengine payload. Arm A's first dev invocation orchestrates common dev preparation."""
import argparse
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from runner.common import ROOT
from runner.cli import main

p=argparse.ArgumentParser();p.add_argument('--arm',required=True,choices=['A','B'])
p.add_argument('--split',required=True,choices=['dev','holdout']);p.add_argument('--authorization',required=True)
p.add_argument('--resume-usage-limit',action='store_true');args=p.parse_args()
base=['--config','configs/stage_b.json','--out','runs','--authorization',args.authorization]
if args.resume_usage_limit: base+=['--resume-usage-limit']
steps=[]
if args.split=='dev' and args.arm=='A' and not (ROOT/'runs/frozen.json').exists():
    steps=[['baseline'],['learn','--arm','B'],['learn','--arm','C'],['freeze']]
steps+=[['evaluate','--arm',args.arm,'--split',args.split]]
if args.arm=='A':
    # Scheduled in A's engine run, but declared exploratory and excluded from
    # primary metrics/critic. Same frozen library, episodes and budgets as before.
    steps+=[['evaluate','--arm','C','--split',args.split]]
for step in steps:
    code=main(step+base)
    if code: sys.exit(code)
