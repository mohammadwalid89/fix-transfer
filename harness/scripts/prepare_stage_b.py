"""Prepare configuration only. Does not authorize, register or execute anything."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from runner.common import ROOT,read,write
cfg=read(ROOT/'configs/stage_b.template.json')
cfg['allow_live']=True
path=ROOT/'configs/stage_b.json'
if path.exists(): raise SystemExit('refusing to overwrite existing Stage B configuration')
write(path,cfg)
print('Prepared configs/stage_b.json; no authorization or execution performed.')
