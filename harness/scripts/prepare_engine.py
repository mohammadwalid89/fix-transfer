"""Write local engine resource configuration; do not create a token or register a plan."""
import os
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from runner.common import ROOT,write
p=ROOT/'config.json'
if p.exists(): raise SystemExit('refusing to overwrite existing engine config')
write(p,{'owner_token_file':'owner.token','min_free_disk_bytes':1073741824,'critic_threshold':.99,
          'scorer_timeout_seconds':300,'projects':{'fixtransfer':{'cores':[min(os.sched_getaffinity(0))],
                                                               'memory_max_bytes':1073741824}}})
print('Created config.json only. Owner must provision owner.token.')
