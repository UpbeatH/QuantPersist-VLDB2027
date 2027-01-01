"""Detached serial runner. One private memory group and one database copy at a time."""
import os, ctypes, mmap, time, json, hashlib, subprocess as sp, sys, shutil, random, traceback
from pathlib import Path
from environment import W,A,verify,read
from build import sha
from s0 import pack

SRC=Path(__file__).resolve().parent
GATE=[101,103,107]
TEST=[607,709,811,919,1009,1103,1201,1301]
T4=Path('/var/tmp/oskt_qp_v99_fair/templates/sql_4gib.sqlite')
def save(file,obj):
    t=file.with_suffix('.part')
    t.write_text(json.dumps(obj,indent=2,sort_keys=True)+'\n')
    os.replace(t,file)
def plan(stage):
    cells=[]
    def cell(seed,label,arm='STOCK',q=0,rate=200,cadence=0,short=0,threshold=1000,scan=0,pins=1,hold=10):
        offset=random.Random(seed).randrange(5000000001)
        cells.append(dict(id=f'{stage}-{seed}-{label}',engine=arm,sync='fdatasync',
            env=dict(SEED=seed,RATE=rate,CADENCE=cadence,PROCESSES=short,THRESHOLD=threshold,Q=q,ACTIVE=scan,
                     OFFSET_NS=offset,PINS=pins,HOLD=hold,ROWS=1048576,WAL2=int(arm=='wal2')),high=768<<20))
    if stage=='S1':
        for i,seed in enumerate(GATE):
            arms=['A','B4','B12','B50','C']
            for j,kind in enumerate(('idle','scan')):
                order=arms[i:]+arms[:i]
                for a in (order if (i+j)%2==0 else order[::-1]):
                    cell(seed,a+'-'+kind,cadence=int(a[1:]) if a.startswith('B') else 0,short=int(a=='C'),scan=j,pins=6)
        assert len(cells)==30
    elif stage=='S2':
        for i,seed in enumerate(GATE):
            for j,(kind,rate,q) in enumerate([('A',200,256),('A',800,256),('B12',250,256),('A',200,64)]):
                arms=['STOCK','BOUND','BOUND+SYNC','STEP','STEP-A','ALG1-FIX'] if q==256 else ['STEP','ALG1-FIX']
                order=arms[i:]+arms[:i]
                for a in (order if (i+j)%2==0 else order[::-1]):
                    cell(seed,f'{kind}-{rate}-q{q}-{a}',a,0 if a=='STOCK' else q,rate,12 if kind=='B12' else 0,threshold=64)
        assert len(cells)==60
    elif stage=='S3':
        for i,seed in enumerate(GATE):
            for j,rate in enumerate([50,100,200,300,400,600,800,1200,1600]):
                arms=['STOCK-1000','STOCK-64','ALG1-FIX','STEP','B12']
                k=(i+j)%5
                order=arms[k:]+arms[:k]
                for a in (order if (i+j)%2==0 else order[::-1]):
                    alg=a in ('ALG1-FIX','STEP')
                    cell(seed,f'{rate}-{a}',a if alg else 'STOCK',256 if alg else 0,rate,
                         12 if a=='B12' else 0,threshold=1000 if a=='STOCK-1000' else 64)
        assert len(cells)==135
    elif stage in ('smoke','verify'):
        for j in (range(3) if stage=="smoke" else [2]):
            cell(101,'smoke'+str(j),rate=8,cadence=12 if j==1 else 0,short=int(j==2),threshold=10,scan=int(j==1),hold=1)
            cells[-1]['env']['OFFSET_NS']=0
    else:
        from formal import plan as formal_plan
        cells=formal_plan(stage)
    assert len(set(c['id'] for c in cells))==len(cells)
    return cells
def compile_driver(where,engine,sync,split=False):
    b=W/'build02'/(engine+'-'+sync)
    lib=b/'libqp.so'
    receipt=json.loads((b/'receipt.json').read_bytes())
    assert sha(lib)==receipt['binary'] and sha(b/'qp.h')==sha(SRC/'qp.h')
    binary=where/b.name
    cmd=['gcc','-std=c11','-O3','-march=native','-Wall','-Wextra','-Werror','-pthread',
         '-I'+str(b),str(SRC/'measure.c'),'-L'+str(b),'-Wl,-rpath,'+str(b),'-lqp','-o',str(binary)]
    if split:
        cmd[1:1]=['-DQP_SPLIT',str(SRC/'persistence.c'),str(SRC/'pmem_wal_mapping.c')]
    sp.run(cmd,check=True)
    return dict(cmd=cmd,sha256=sha(binary),cmd_source=sha(SRC/'measure.c'),lib=receipt)
def cold(path):
    with path.open('r+b') as f:
        fd=f.fileno()
        os.fsync(fd)
        os.posix_fadvise(fd,0,0,os.POSIX_FADV_DONTNEED)
        with mmap.mmap(fd,0,access=mmap.ACCESS_COPY) as space:
            n=len(space)
            bits=(ctypes.c_ubyte*((n+4095)//4096))()
            addr=ctypes.addressof(ctypes.c_char.from_buffer(space))
            if ctypes.CDLL(None).mincore(ctypes.c_void_p(addr),ctypes.c_size_t(n),bits):
                raise OSError('mincore')
            nr=sum(x&1 for x in bits)
            return dict(bytes=n,resident_pages=nr)
def counters():
    return [int(x) for x in read('/sys/block/nvme0n1/stat').split()]
def idle(log):
    # Non-overlapping quiet windows. Never include any database activity.
    while True:
        a=counters(); t=time.monotonic_ns()
        import select
        select.poll().poll(10000)
        b=counters();dt=time.monotonic_ns()-t
        n=(b[6]-a[6])*512
        with log.open('a') as f:f.write(json.dumps(dict(from_ns=t,elapsed_ns=dt,bytes=n))+'\n')
        if dt>=10**10 and 0<=n<1048576:return
def execute(root,bins,c):
    out=root/c['id'];out.mkdir()
    save(out/'cell.json',c)
    assert verify()['status']=='PASS_READBACK'
    work=bins.parent/c['id'];work.mkdir()
    db=work/'db.sqlite'
    assert shutil.disk_usage(work).free>32<<30
    from formal import template,setup
    base=template(c['env']['ROWS'])
    shutil.copyfile(base,db)
    coldcert=cold(db)
    save(out/'cold.json',coldcert)
    assert coldcert['resident_pages']==0 and coldcert['bytes']==base.stat().st_size>=c['env']['ROWS']*4096
    cg=Path('/sys/fs/cgroup')/('oskt_v102_'+c['id'])
    cg.mkdir()
    def contain():
        (cg/'cgroup.procs').write_text(str(os.getpid()))
    try:
        for k,v in [('memory.swap.max',0),('memory.max',2*c['high']),('memory.high',c['high'])]:
            (cg/k).write_text(str(v))
            assert int(read(cg/k))==v
        exe=bins/(c['engine']+'-'+c['sync'])
        home=read('/proc/self/cgroup').split('::')[-1]
        assert home.startswith('/system.slice/oskt-v102-')
        env=dict(os.environ,DB_PATH=str(db),VERIFY_PROCS='/sys/fs/cgroup'+home+'/cgroup.procs',**{k:str(v) for k,v in c['env'].items()})
        with setup(db,env,out,c):
            idle(out/'quiet.jsonl')
            before=counters()
            with (out/'stdout.log').open('x') as f:
                if c['id'].startswith('S5-'):
                    # Do not fork a Python child with a preexec hook while a trace consumer exists.
                    command=['bash','-ec','echo $$ > "$1/cgroup.procs"; exec taskset -c 0-25 "$2"','group',cg,exe]
                    r=sp.run(command,env=env,cwd=out,stdout=f,stderr=sp.STDOUT)
                else:
                    r=sp.run(['taskset','-c','0-25',exe],env=env,cwd=out,preexec_fn=contain,
                             stdout=f,stderr=sp.STDOUT)
        save(out/'control.json',dict(rc=r.returncode,before=before,after=counters(),cg={
            k:read(cg/k) for k in ['memory.swap.max','memory.max','memory.high','memory.events',
                    'memory.peak','memory.swap.peak','cpu.stat','io.stat']}))
        r.check_returncode()
    finally:
        if not read(cg/'cgroup.procs'):cg.rmdir()
    result=json.loads((out/'completed.json').read_bytes())
    assert result['integrity']=='ok' and result['changes']==3*result['requests']
    assert len((out/'requests.csv').read_text().splitlines())==result['requests']+1
    assert len((out/'pins.csv').read_text().splitlines())==c['env']['PINS']+1
    save(out/'manifest.json',{p.name:dict(sha=sha(p),size=p.stat().st_size) for p in out.iterdir()})
    assert work.parent==bins.parent and work.name==c['id'] and not work.is_symlink()
    shutil.rmtree(work)
def carry_s5(root,cells,builds):
    parent=os.environ['PREDECESSOR']
    assert parent.isalnum() and parent.startswith('s5') and parent!=root.name
    old=A/parent
    receipt=json.loads((A/(parent+'.json')).read_bytes())
    archive=A/(parent+'.tar.zst')
    assert receipt['attempt']==parent and receipt['stage']=='S5' and receipt['status']=='FAILED'
    assert receipt['environment']['status']=='PASS_READBACK'
    assert sha(archive)==receipt['archive']['sha256']==os.environ['PREDECESSOR_SHA']
    sp.run(['tar','--zstd','-df',archive,'-C',old],check=True)
    assert json.loads((old/'terminal.json').read_bytes())=={k:v for k,v in receipt.items() if k!='archive'}
    for name in ['plan.json','POLICY.json']:
        assert sha(old/name)==sha(root/name)
    previous=json.loads((old/'builds.json').read_bytes())
    assert set(previous)==set(builds)
    for key in builds:
        for k in ['sha256','cmd_source','lib']:assert builds[key][k]==previous[key][k],(key,k)
    done=list(receipt['completed'])
    assert done==[c['id'] for c in cells[:len(done)]] and len(done)<len(cells)
    interrupted=old/cells[len(done)]['id']
    for name in ['stdout.log','requests.csv','completed.json','control.json']:
        assert not (interrupted/name).exists()
    assert not any((old/c['id']).exists() for c in cells[len(done)+1:])
    for cid in done:
        shutil.copytree(old/cid,root/cid)
        item=root/cid
        mf=json.loads((item/'manifest.json').read_bytes())
        assert mf=={p.name:dict(size=p.stat().st_size,sha=sha(p)) for p in item.iterdir() if p.name!='manifest.json'}
    save(root/'predecessor.json',receipt)
    return done

def main():
    stage,attempt=sys.argv[1:]
    assert not sys.flags.optimize
    root=A/attempt;root.mkdir()
    work=W/attempt;work.mkdir()
    bins=work/'bin';bins.mkdir()
    cells=plan(stage)
    if stage in ('S6A','S6B','S6C'):
        selection=json.loads((W/'S6_QUEUE.json').read_bytes())
        assert sha(W/'S6_QUEUE.json')==os.environ['QUEUE_SHA256']
        selected=next(t for t in selection['groups'] if t['name']==attempt)
        assert selected['stage']==stage
        cells=[r for r in cells if r['id'] in selected['rows']]
        assert cells==selected['plan']
        assert len(set(c['env']['SEED'] for c in cells))==len(TEST)
        shutil.copyfile(W/'S6_QUEUE.json',root/'S6_QUEUE.json')
    save(root/'plan.json',cells)
    if stage=='S3':
        prediction=W/'PREDICTION.json'
        assert sha(prediction)==os.environ['PREDICTION_SHA256']
        shutil.copyfile(prediction,root/prediction.name)
    if stage in ('S3A','S5','S6A','S6B','S6C'):
        shutil.copyfile(W/'POLICY.json',root/'POLICY.json')
    shutil.copytree(SRC,root/'source')
    start=time.time_ns()
    completed=[]
    status='FAILED'
    try:
        builds={a+'-'+s:compile_driver(bins,a,s,stage.startswith(('S5','S6'))) for a,s in sorted({(c['engine'],c['sync']) for c in cells})}
        save(root/'builds.json',builds)
        if 'PREDECESSOR' in os.environ:
            assert stage=='S5'
            completed=carry_s5(root,cells,builds)
        for c in cells[len(completed):]:
            save(root/'progress.json',dict(done=completed,active=c['id'],utc=time.time_ns()))
            execute(root,bins,c)
            completed.append(c['id'])
        status='COMPLETE'
    except BaseException:
        (root/'failure.txt').write_text(traceback.format_exc())
        raise
    finally:
        save(root/'progress.json',dict(done=completed,active=None,utc=time.time_ns()))
        check=verify()
        report=dict(stage=stage,attempt=attempt,status=status,completed=completed,planned=len(cells),started=start,end=time.time_ns(),environment=check)
        save(root/'terminal.json',report)
        report['archive']=pack(root,A/(attempt+'.tar.zst'))
        save(A/(attempt+'.json'),report)
        assert check['status']=='PASS_READBACK'
if __name__=='__main__':main()
