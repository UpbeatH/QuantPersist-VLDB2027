"""Conditional standalone 16-writer submission supplement. No main archive IO."""
from pathlib import Path
import sys, os, time, json, shutil, hashlib, traceback, datetime as dt
import environment as env

LABEL='s6b_16c_supp'
DEST=Path('/mnt/pmem1_dax/oskt_v102_supp_archives')
SCRATCH=env.W/LABEL
Q='783cec4cfd3dac9d1999ac565cfb3baa474af96b838cd7e4ccb54d2b174464d3'
P='4a0d893a5f996e7d39a52d8f384fa795e1b98f0afad41d4ee00ffbfd5ff3c3e0'
BASE='a71373d29161a46332a24e5ed1e4004b521f0b2a0d9a2022ab24e0e0cd4d3da0'
APPROVAL='a9897a2ff7f2f0ece1005e31531f8b28453997b9a316fd85d5a3b35a6e038484'
DIRECTIVE='7d391bd0484cdd12d4fa72325bfe9c67e95902bf9669f2a4ab1bb7931fedcf2d'
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def load(p):return json.loads(p.read_bytes())
def save(path,obj):
    with path.open('x') as f:json.dump(obj,f,indent=2,allow_nan=False);f.write('\n')
def eligibility(input_dir):
    seal=load(input_dir/'seal.json')
    assert seal['local']==seal['tracking']==seal['remote'] and len(bytes.fromhex(seal['remote']))==20
    at=dt.datetime.fromtimestamp(seal['push_verified_ns']/1e9,dt.timezone(dt.timedelta(hours=8)))
    assert at.date()==dt.date(2027,1,1) and dt.time(6,20)<=at.time()<dt.time(7,30)
    for key in ('POST_CLEANUP.json','LOCK_RELEASE.json','FINAL_REPLAY.json','NOT_MEASURED.json'):
        assert digest(input_dir/key)==seal[key]
    for key in ('POST_CLEANUP.json','LOCK_RELEASE.json'):
        assert load(input_dir/key)['status']=='PASS_READBACK'
    result=load(input_dir/'FINAL_REPLAY.json')
    assert result['status']=='PASS' and not result['mismatches'] and result['s6_groups']==['s6ag01','s6ag02','s6ag03']
    assert digest(input_dir/'baseline.json')==BASE and digest(input_dir/'S0.json')==APPROVAL
    return seal
def run():
    assert not sys.flags.optimize
    assert DEST.resolve()==DEST and DEST.parent.is_mount()
    assert DEST.is_dir() and {p.name for p in DEST.iterdir()}=={'inputs'}
    env.A=DEST
    import panel,formal
    from s0 import pack
    inp=DEST/'inputs'
    sealed=eligibility(inp)
    # Standalone public artifact package
    assert digest(env.W/'S6_QUEUE.json')==os.environ['QUEUE_SHA256']==Q
    assert digest(env.W/'POLICY.json')==os.environ['POLICY_SHA256']==P
    queue=load(env.W/'S6_QUEUE.json')
    origin=next(i for i in queue['groups'] if i['name']=='s6bg13')
    assert origin['stage']=='S6B' and origin['medium']=='single' and origin['rate']==200 and origin['procs']==16
    assert origin['database_rows']==1048576 and origin['hold']==10
    cells=[r for r in formal.plan('S6B') if r['id'] in origin['rows']]
    assert len(cells)==32 and cells==origin['plan']
    assert all(r['env']['ACTIVE'] and r['env']['PINS']==6 for r in cells)
    missing=load(inp/'NOT_MEASURED.json')
    assert [r['id'] for r in missing if r['group']=='s6bg13' and r['status']=='NOT_MEASURED']==origin['rows']
    # The main queue stays sealed. Only the archive namespace names this
    # measurement. Original identifiers provide a one-to-one design crosswalk.
    shutil.copyfile(inp/'baseline.json',DEST/'baseline.json')
    assert env.verify()['status']=='PASS_READBACK'
    root=DEST/LABEL;root.mkdir(mode=0o700)
    SCRATCH.mkdir(mode=0o700);bins=SCRATCH/'bin';bins.mkdir()
    shutil.copytree(panel.SRC,root/'source')
    shutil.copytree(inp,root/'inputs')
    for file in ('S6_QUEUE.json','POLICY.json'):shutil.copyfile(env.W/file,root/file)
    panel.save(root/'plan.json',cells)
    start=time.time_ns()
    done=[];status='FAILED'
    try:
        builds={a+'-'+s:panel.compile_driver(bins,a,s,True) for a,s in sorted({(c['engine'],c['sync']) for c in cells})}
        assert all(b['lib'] in load(inp/'S0.json')['builds'] for b in builds.values())
        panel.save(root/'builds.json',builds)
        for cell in cells:
            panel.save(root/'progress.json',dict(done=done,active=cell['id'],utc=time.time_ns()))
            panel.execute(root,bins,cell)
            done.append(cell['id'])
        status='COMPLETE'
    except BaseException:
        (root/'failure.txt').write_text(traceback.format_exc())
        raise
    finally:
        panel.save(root/'progress.json',dict(done=done,active=None,utc=time.time_ns()))
        report=dict(stage='S6B',attempt=LABEL,standalone=True,origin_design=origin['name'],status=status,
                    planned=len(cells),completed=done,started=start,end=time.time_ns(),environment=env.verify(),
                    directive_sha256=DIRECTIVE,main_seal=sealed['remote'])
        panel.save(root/'terminal.json',report)
        report['archive']=pack(root,DEST/(LABEL+'.tar.zst'))
        save(DEST/(LABEL+'.json'),report)
        assert report['environment']['status']=='PASS_READBACK'
def cleanup(out):
    env.A=DEST
    index=load(DEST/(LABEL+'.json'))
    archive=DEST/(LABEL+'.tar.zst')
    audit=load(out/'S6B_AUDIT.json')
    assert audit['archive']==index['archive'] and digest(archive)==index['archive']['sha256']
    assert audit['verified']==32 and not audit['mismatches'] and audit['readback']=='PASS_READBACK'
    assert env.verify()['status']=='PASS_READBACK'
    bins=SCRATCH/'bin'
    assert SCRATCH.resolve()==SCRATCH and set(SCRATCH.iterdir())=={bins} and bins.resolve()==bins
    builds=load(DEST/LABEL/'builds.json')
    assert sorted(p.name for p in bins.iterdir())==sorted(builds)
    for k,b in builds.items():
        f=bins/k
        assert f.resolve()==f and f.stat().st_nlink==1 and digest(f)==b['sha256']
    for k in builds:(bins/k).unlink()
    bins.rmdir();SCRATCH.rmdir()
    x=env.verify()
    x.update(scratch_removed=not SCRATCH.exists(),audit=digest(out/'S6B_AUDIT.json'))
    save(DEST/'POST_CLEANUP.json',x)
    assert x['status']=='PASS_READBACK' and x['scratch_removed']
    print(x['status'],index['archive'])
if __name__=='__main__':
    assert not sys.flags.optimize
    if sys.argv[1]=='run':run()
    elif sys.argv[1]=='cleanup':cleanup(Path(sys.argv[2]))
    else:raise ValueError(sys.argv)
