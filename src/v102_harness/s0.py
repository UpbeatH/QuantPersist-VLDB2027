from environment import W,A,verify
from build import NAMES,sha
import json,subprocess as sp,sys,shutil,time,csv,collections

def pack(source,dest):
    assert not dest.exists()
    sp.run(['tar','--zstd','-cf',dest,'-C',source,'.'],check=True)
    sp.run(['tar','--zstd','-df',dest,'-C',source],check=True)
    return dict(file=str(dest),bytes=dest.stat().st_size,sha256=sha(dest))

def main():
    out=W/sys.argv[1]
    out.mkdir()
    (out/'regression').mkdir()
    receipts={}
    for n in NAMES:
        p=W/'reg01'/n/'result.json'
        r=json.loads(p.read_bytes())
        assert r['name']==n and r['integrity']=='ok' and r['snapshot_row_checks']==375000
        large=r['large_tx']
        assert large['log']==5000 and large['rc']==0
        calls=r.pop('restart_steps')
        if n=='ALG1':
            assert len(calls)==200 and all(m['rc']==4 for m in calls)
        elif n=='wal2':assert r['restart']=='CLOSE_DRAIN_ONLY'
        else:
            assert all(not m['rc'] for m in calls)
            assert calls[-1]['log']==calls[-1]['done'] and calls[0]['log']>0
        receipts[n]=dict(**r,calls=len(calls),first=calls[0],last=calls[-1])
        shutil.copyfile(p,out/'regression'/(n+'.json'))
    for name in ['build01.log','build02.log','wal2-01.log','claims01.log','claims02.log','reg01.log',
                 'build02/build.json','v99-audit02.json','preflight.json']:
        shutil.copyfile(W/name,out/name.split('/')[-1])
    for p in (W/'build01').glob('*/gcc.log'):shutil.copyfile(p,out/(p.parent.name+'.log'))
    for p in (W/'build02').glob('*/libqp.so'):
        b=json.loads((p.parent/'receipt.json').read_bytes())
        assert b['binary']==sha(p) and len(b['undefined'])==1 and ' '+b['sync']+'@' in b['undefined'][0]
    for p in [W/'src02',W/'src03',sys.modules['__main__'].__file__]:
        from pathlib import Path
        p=Path(p)
        if p.is_file(): p=p.parent
        shutil.copytree(p,out/p.name)
    shutil.copytree(W/sys.argv[2],out/'ledger')
    shutil.copyfile(W/'inputs/V32_INDEPENDENT_PANEL_METRICS.json',out/'V32_INDEPENDENT_PANEL_METRICS.json')
    report=dict(restart=receipts,builds=json.loads((out/'build.json').read_bytes()),
                v99=json.loads((out/'v99-audit02.json').read_bytes()),
                claims=collections.Counter(r['status'] for r in csv.DictReader((out/'ledger/claims.csv').open())),
                manuscript=dict(git_blob='3353216945ecbf93e04bc07de15cd5be4ac3e2ae',sha256=sha(W/'manuscript.input')),
                handoff={},
                environment=verify(),utc_ns=time.time_ns())
    assert report['environment']['status']=='PASS_READBACK' and len(report['builds'])==13
    (out/'summary.json').write_text(json.dumps(report,indent=2))
    report['archive']=pack(out,A/(out.name+'.tar.zst'))
    (A/(out.name+'.json')).write_text(json.dumps(report,indent=2))
    print(report['archive'])

if __name__=='__main__':main()
