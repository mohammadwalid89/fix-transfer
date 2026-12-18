"""Stage A snapshot only. Re-pinning after registration requires owner-reviewed amendment."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runner.common import CAL, POOL, STAGE0, ENGINE, ROOT, filehash, write

paths = [POOL/'pool_manifest.json', POOL/'SAMPLING_RULE.md', POOL/'CASE_POOL.md',
         CAL/'suite/tier1/check.py', CAL.parent/'FIX_PROPOSAL_PI_AUTH.md',
         STAGE0/'tools/score.py', STAGE0/'tools/ready_check.py', STAGE0/'run.log',
         ENGINE/'README.md', ENGINE/'bin/rengine', ENGINE/'rengine/engine.py',
         Path('/srv/projects/portfolio-builds/ad-datasets/agentabstain/README.md')]
paths += [STAGE0/'results/scores_stage0.json',
          Path('/srv/projects/portfolio-builds/ad-integrate-20261118/suite/tier1/records/tier1_set.json'),
          Path('/srv/projects/portfolio-builds/ad-datasets/agentabstain/abstention_factory/runtime/registry.py'),
          POOL/'scripts/build_aa_repairs.py']
recorded=sorted(Path('/srv/projects/portfolio-builds/ad-integrate-20261118').glob('RUN_STAGE0_B[12]/episodes/*.json'))
runtime = sorted((CAL/'tree_v14b/vera').rglob('*.py'))
write(ROOT/'inputs.lock.json', {'files': {str(p): filehash(p) for p in paths},
                                'runtime_files': {str(p): filehash(p) for p in runtime},
                                'recorded_stage0_files': {str(p): filehash(p) for p in recorded}})
