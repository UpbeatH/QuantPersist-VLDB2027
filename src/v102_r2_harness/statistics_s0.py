from cut_replay import sealed,sha
from recompute_r2 import replay
from environment import verify,A
import json,sys
from pathlib import Path
src=Path(__file__).resolve().parent
assert verify()['status']=='PASS_READBACK'
raw,arc=sealed(Path(sys.argv[1]),'s1a')
ref=json.loads((src/'ROW_SHA256.json').read_bytes())
rows={}
for p in src.glob('S1-*.json'):
    key=p.stem
    row=replay({k.split('/',1)[1]:v for k,v in raw.items() if k.startswith(key+'/')})
    digest=sha((json.dumps(row,indent=2)+'\n').encode())
    assert digest==ref[key]
    extra=row.pop('drain_service_ns')
    assert row==json.loads(p.read_bytes())
    rows[key]=dict(export=sha(p.read_bytes()),manifest=digest,extra_drain_service_ns=extra)
assert len(rows)==30
with (A/'S1_MANIFEST_RECONCILIATION.json').open('x') as f:
    json.dump(dict(archive=arc,rows=rows,changed_original_fields=0,readback=verify()),f,indent=2)
