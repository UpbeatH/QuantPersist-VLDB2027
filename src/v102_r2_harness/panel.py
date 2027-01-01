"""Detached serial runner. One private memory group and one database copy at a time."""
import os, ctypes, mmap, time, json, hashlib, subprocess as sp, sys, shutil, random, traceback
from pathlib import Path
from environment import W,A,verify,read
def sha(p):
    with p.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def pack(source,dest):
    assert not dest.exists()
    sp.run(['tar','--zstd','-cf',dest,'-C',source,'.'],check=True)
    sp.run(['tar','--zstd','-df',dest,'-C',source],check=True)
    return dict(file=str(dest),bytes=dest.stat().st_size,sha256=sha(dest))



SRC=Path(__file__).resolve().parent
def save(file,obj):
    t=file.with_suffix('.part')
    t.write_text(json.dumps(obj,indent=2,sort_keys=True)+'\n')
    os.replace(t,file)

TEST=[607,709,811]
ARMS={'STOCK-1000':('STOCK',0,1000),'STOCK-64':('STOCK',0,64),'wal2':('wal2',0,64),
      'STEP':('STEP',256,64),'QP':('ALG1-FIX',256,64)}
def cell(stage,seed,tag,arm,rate=200,short=0,scan=0,pins=3,zipf=0,q=None):
    eng,quantum,th=ARMS[arm]
    return dict(id=f'{stage}-{seed}-{tag}-{arm}',engine=eng,sync='fdatasync',media='single',wbt=2000,
        env=dict(SEED=seed,RATE=rate,CADENCE=0,PROCESSES=short,THRESHOLD=th,Q=quantum if q is None else q,
                 ACTIVE=scan,OFFSET_NS=random.Random(seed).randrange(5000000001),PINS=pins,HOLD=10,
                 ROWS=4194304,WAL2=int(eng=='wal2'),ZIPF=zipf),high=3072<<20)

def plan(stage):
    out=[]
    for seed in TEST:
        if stage=='R2E1':
            block=[cell(stage,seed,f'{m}-{"scan" if s else "idle"}',a,short=int(m=='C'),scan=s)
                   for m in 'AC' for s in (0,1) for a in ARMS]
        elif stage=='R2E2':
            block=[cell(stage,seed,f'z{z}',a,pins=1,zipf=z)
                   for z in (0,990) for a in ('STOCK-1000','STOCK-64','STEP','QP')]
        elif stage=='qual':
            return [cell(stage,101,'scan','QP',scan=1,pins=1),cell(stage,101,'z990','STOCK-64',pins=1,zipf=990)]
        else:raise ValueError(stage)
        random.Random(f'{stage}:{seed}').shuffle(block)
        out+=block
    return out
def compile_driver(where,engine,sync,split=False):
    b=Path('/var/tmp/oskt_v102_work/build02')/(engine+'-'+sync)
    lib=b/'libqp.so'
    receipt=json.loads((b/'receipt.json').read_bytes())
    assert sha(lib)==receipt['binary'] and sha(b/'qp.h')==sha(SRC/'qp.h')
    assert receipt in json.loads((SRC/'S0.json').read_bytes())['builds']
    binary=where/b.name
    cmd=['gcc','-std=c11','-O3','-march=native','-Wall','-Wextra','-Werror','-pthread',
         '-I'+str(b),str(SRC/'measure.c'),'-L'+str(b),'-Wl,-rpath,'+str(b),'-lqp','-lm','-o',str(binary)]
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
    cg=Path('/sys/fs/cgroup')/('oskt_v102r2_'+c['id'])
    cg.mkdir()
    def contain():
        (cg/'cgroup.procs').write_text(str(os.getpid()))
    try:
        for k,v in [('memory.swap.max',0),('memory.max',2*c['high']),('memory.high',c['high'])]:
            (cg/k).write_text(str(v))
            assert int(read(cg/k))==v
        exe=bins/(c['engine']+'-'+c['sync'])
        home=read('/proc/self/cgroup').split('::')[-1]
        assert home.startswith('/system.slice/oskt-v102r2-')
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
                    'memory.stat','memory.peak','memory.swap.peak','cpu.stat','io.stat']}))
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
def main():
    stage,attempt=sys.argv[1:]
    assert not sys.flags.optimize
    root=A/attempt;root.mkdir()
    work=W/attempt;work.mkdir()
    bins=work/'bin';bins.mkdir()
    cells=plan(stage)
    if stage!='qual':
        assert cells==json.loads((SRC/(stage+'.json')).read_bytes())
        cells=[x for x in cells if x['env']['SEED']==int(os.environ['BLOCK'])]
        assert len(cells)==(20 if stage=='R2E1' else 8)
    save(root/'plan.json',cells)
    shutil.copytree(SRC,root/'source')
    start=time.time_ns()
    completed=[]
    status='FAILED'
    try:
        builds={a+'-'+s:compile_driver(bins,a,s,stage.startswith(('S5','S6'))) for a,s in sorted({(c['engine'],c['sync']) for c in cells})}
        save(root/'builds.json',builds)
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
