"""Prepare an unsigned request. Only the owner may turn this into authorization."""
import sys
import argparse
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from runner.common import ROOT,digest,filehash,local,read,write
ap=argparse.ArgumentParser(description=__doc__)
ap.add_argument('--config',default='configs/stage_b.json')
ap.add_argument('--out',default='approval_request.json')
args=ap.parse_args()
config_path=local(args.config)
cfg=read(config_path)
cv=config_path.name=='cv_live.json'
output=local(args.out)
if output.name=='owner_authorization.json':
    ap.error('emit an unsigned request; the lead records owner authorization separately')
write(output,{'approved_by':'','stage':'B','plan_sha256':filehash(ROOT/'plan_ft1.json'),
      'config_sha256':filehash(config_path) if cv else digest(cfg),'holdout_unlocked':False,
      'config_file':str(config_path.relative_to(ROOT)),
      'config_hash_format':'file bytes SHA-256' if cv else 'legacy canonical JSON SHA-256',
      'design':'Change order 3: five-fold GroupKFold; 763 pairs / 35 families',
      'cv_manifest_sha256':filehash(ROOT/'cv_folds.json'),
      'execution_authorized':False,
      'instructions':'Unsigned request only. The lead records Mohammad\'s Dec 16 15:28 PKT (overnight only) and Dec 17 12:59 PKT approvals and fills approved_by before copying to owner_authorization.json. Live CV requires allow_live=true and exact config-file/plan hashes. Disclosed deviation: grouped CV has no rengine run or holdout unlock; integrity rests on fold isolation, fixed order, append-only journals and the unchanged strict scorer. Builder does not sign or create owner_authorization.json.'})
print('Wrote unsigned '+str(output.relative_to(ROOT))+'; no approval or execution.')
