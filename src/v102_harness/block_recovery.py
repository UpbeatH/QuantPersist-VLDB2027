"""Block-level fault experiments on checked private file-backed volumes only."""
import os,sys,json,subprocess as sp,shutil,random,time,hashlib,selectors
from pathlib import Path
from contextlib import ExitStack,contextmanager
from environment import A,W,verify
from panel import SRC,idle,save
from durability import Engine,link,checkpoint
from s0 import pack
from build import sha

SECOND=Path('/mnt/nvme1/oskt_v102_work')
MON=time.monotonic_ns
def run(*args,timeout=60):
    return sp.check_output(args,timeout=timeout,text=True).strip()
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def statid(p):return f'{os.major(p.stat().st_rdev)}:{os.minor(p.stat().st_rdev)}'

class Image:
    def __init__(self,root,mb):
        assert W in root.parents or SECOND in root.parents
        assert root.resolve()==root and not root.exists()
        root.mkdir(mode=0o700)
        self.root=root
        self.mount=root/'data';self.mount.mkdir()
        self.image=root/'image'
        self.name='oskt_v102_'+str(os.getpid())+'_'+root.name
        self.node=Path('/dev/mapper')/self.name
        self.mb=mb
        self.info=dict(name=self.name,mb=mb,image=str(self.image))
        self.active=False
    def own_loop(self):
        assert self.loop.startswith('/dev/loop') and self.loop[9:].isdigit()
        assert run('losetup','-n','-O','BACK-FILE',self.loop)==str(self.image)
        assert run('losetup','-n','-O','DIO',self.loop)=='1'
    def own_dm(self):
        self.own_loop()
        assert self.node.is_block_device() and statid(self.node)==self.mid
        sysdir=Path('/sys/dev/block')/self.mid
        assert (sysdir/'dm/name').read_text().strip()==self.name
        assert {x.name for x in (sysdir/'slaves').iterdir()}=={Path(self.loop).name}
    def attach(self):
        self.own_dm()
        assert not self.mount.is_mount()
        run('mount','-t','ext4','-o','nosuid,nodev,noexec,noatime',self.node,self.mount)
        assert self.mount.is_mount() and self.mount.stat().st_dev==self.node.stat().st_rdev
    def detach(self):
        self.own_dm()
        if self.mount.is_mount():
            assert self.mount.stat().st_dev==self.node.stat().st_rdev
            run('umount',self.mount)
    def tables(self,drop):
        return f'0 {self.n} '+(f'flakey {self.did} 0 0 3600 1 drop_writes' if drop else f'linear {self.did} 0')
    @contextmanager
    def private(self):
        assert not self.node.exists() and shutil.disk_usage(self.root).free>(self.mb+2048)<<20
        with self.image.open('xb') as f:
            os.posix_fallocate(f.fileno(),0,self.mb<<20)
        self.loop=run('losetup','--find','--show','--direct-io=on',self.image)
        self.own_loop()
        try:
            self.n=int(run('blockdev','--getsz',self.loop))
            assert self.n==self.mb*2048
            self.did=statid(Path(self.loop))
            run('dmsetup','create',self.name,'--table',self.tables(False))
            self.mid=statid(self.node)
            self.info.update(loop=self.loop,source=self.did,target=self.mid)
            try:
                self.own_dm()
                run('mkfs.ext4','-q','-E','nodiscard,lazy_itable_init=0,lazy_journal_init=0',self.node)
                self.attach()
                yield self
            finally:
                self.detach()
                self.own_dm()
                run('dmsetup','remove','--retry',self.name)
                assert not self.node.exists()
        finally:
            self.own_loop()
            assert not list((Path('/sys/dev/block')/self.did/'holders').iterdir())
            run('losetup','-d',self.loop)
        # No other files, device mappings or directories are removed.
        assert self.image.is_file() and self.image.stat().st_nlink==1
        self.image.unlink()
def switch(volumes,drop):
    """Stage both tables, quiesce both devices and resume only after joint barrier."""
    suspended=[]
    notes=[]
    try:
        for d in volumes:
            d.own_dm()
            assert run('dmsetup','table',d.name)==d.tables(not drop)
            run('dmsetup','reload',d.name,'--table',d.tables(drop))
        for d in volumes:
            run('dmsetup','suspend','--noflush',d.name)
            suspended.append(d)
            notes.append(dict(suspended=MON()))
    finally:
        for i,d in enumerate(suspended):
            run('dmsetup','resume',d.name)
            notes[i]['resumed']=MON()
    for v,d in zip(notes,volumes):
        v['table']=run('dmsetup','table',d.name)
        assert v['table']==d.tables(drop)
    assert max(x['suspended'] for x in notes)<min(x['resumed'] for x in notes)
    return notes

def boundary(p):
    with selectors.DefaultSelector() as sel:
        sel.register(p.stdout,selectors.EVENT_READ)
        if not sel.select(120):raise TimeoutError('private writer waiting')
        line=p.stdout.readline()
        if not line:raise RuntimeError('fixture exited')
        return line.decode().strip()

# Each full transaction updates ten rows, accumulating 800 distinct payloads.
def db_writer(so,db,target,seed,kind,at):
    eng=Engine(so,db,None if target=='-' else target)
    w=eng.connect()
    rd=eng.connect()
    rd.sql('begin;select version from kv where id=0')
    order=random.Random(seed).sample(range(262144),800)
    for i in range(80):
        batch=','.join(map(str,order[10*i:10*i+10]))
        w.sql(f'begin immediate;update kv set version={seed},payload=cast(printf("%03960d",{seed}) as blob) where id in ({batch});commit')
        print('ACK',i,MON(),flush=True)
    assert w.rows('select count(*) from kv where version!=0')==[('800',)]
    rd.sql('commit')
    print('RELEASE',MON(),flush=True)
    eng.lib.qp_trip(kind,at)
    for _ in range(16):
        m=checkpoint(w,256)
        if m['log']==m['done']:break
    assert m['log']==m['done']
    print('DRAIN',MON(),flush=True)
    assert input()=='END'
def make_db(db):
    assert not db.exists()
    run('/usr/bin/sqlite3','-batch','-bail',db,
        'pragma page_size=4096;create table kv(id integer primary key,version integer not null,payload blob not null);'
        'with recursive x(i) as (values(0) union all select i+1 from x where i<262143) '
        'insert into kv select i,0,zeroblob(3960) from x;pragma journal_mode=wal;')
    assert db.stat().st_size>=1<<30
    assert run('/usr/bin/sqlite3','-batch','-bail',db,'pragma integrity_check;select count(*) from kv;')=='ok\n262144'
def recover(db,wal,seed):
    # Stock SQLite must see the secondary WAL at the ordinary database name.
    evidence=dict(bytes=db.stat().st_size,main=digest(db),wal=digest(wal),wal_size=wal.stat().st_size)
    assert evidence['bytes']>=1<<30 and evidence['wal_size']>0
    if wal.parent!=db.parent:
        assert not Path(str(db)+'-wal').exists()
        shutil.copyfile(wal,str(db)+'-wal')
        assert digest(Path(str(db)+'-wal'))==evidence['wal']
    Path(str(db)+'-shm').unlink(missing_ok=True)
    expected=sorted(random.Random(seed).sample(range(262144),800))
    observed=run('/usr/bin/sqlite3','-batch','-bail',db,
        f'pragma integrity_check;select count(*),sum((version=0 and payload!=zeroblob(3960)) or '
        f'(version!=0 and (version!={seed} or payload!=cast(printf("%03960d",{seed}) as blob)))) from kv;'
        'select id from kv where version!=0 order by id;',timeout=180).splitlines()
    evidence.update(integrity=observed[0],ledger=observed[1],keys=list(map(int,observed[2:])))
    assert observed[:2]==['ok','262144|0'] and evidence['keys']==expected
    return evidence

def trial(bins,root,volumes,arm,index,seed):
    files=[d.mount/'marker' for d in volumes]
    for marker in files:
        with marker.open('wb') as f:
            f.write(b'0'*4096);f.flush();os.fsync(f.fileno())
    db=volumes[0].mount/'case.db'
    dual=len(volumes)>1
    wal=volumes[-1].mount/('separate.wal' if dual else 'case.db-wal')
    assert all(not p.exists() for p in (db,wal))
    make_db(db)
    kind=1 if index%5 else 2
    at=random.Random(seed).randint(1,740 if kind==1 else 3)
    n=f'{arm}-{len(volumes)}-{index:03}'
    record=dict(name=n,index=index,seed=seed,engine=arm,kind=kind,at=at,devices=[d.info for d in volumes])
    idle(root/(n+'.quiet.jsonl'))
    writer=[sys.executable,Path(__file__).resolve(),'writer',bins/(arm+'-fixture.so'),db,wal if dual else '-',str(seed),str(kind),str(at)]
    path=root/(n+'.json')
    try:
        with (root/(n+'.err')).open('xb') as err, sp.Popen(writer,stdin=sp.PIPE,stdout=sp.PIPE,stderr=err,bufsize=0) as p:
            try:
                acks=[]
                for j in range(80):
                    tag,seq,t=boundary(p).split()
                    assert tag=='ACK' and int(seq)==j
                    acks.append(int(t))
                tag,t=boundary(p).split()
                assert tag=='RELEASE' and boundary(p)=='BOUNDARY'
                record.update(ack=acks,released=int(t),ready=MON())
                save(path,record)
                record['drop']=switch(volumes,True)
                record['resumed_at']=MON()
                p.stdin.write(b'G\n')
                tag,t=boundary(p).split()
                assert tag=='DRAIN'
                record['end']=int(t)
                for marker in files:
                    with marker.open('r+b') as f:
                        f.write(b'1'*4096);f.flush();os.fsync(f.fileno())
            finally:
                if p.poll() is None:p.kill()
                record['termination']=p.wait()
                assert p.returncode==-9
        for d in volumes:d.detach()
        record['restore']=switch(volumes,False)
        for d in volumes:
            d.own_dm()
            run('blockdev','--flushbufs',d.node)
            record.setdefault('image_sha256',[]).append(digest(d.image))
            d.attach()
        record['marker']=[marker.read_bytes()==b'0'*4096 for marker in files]
        assert all(record['marker'])
        record['recovered']=recover(db,wal,seed)
        record['ok']=True
    finally:
        save(path,record)
    for f in (db,wal,Path(str(db)+'-wal'),Path(str(db)+'-shm')):
        if f.exists():
            assert f.parent in [d.mount for d in volumes] and f.is_file() and not f.is_symlink()
            f.unlink()
    return record
def execute(attempt,qualify):
    assert verify()['status']=='PASS_READBACK'
    assert run('findmnt','-M','/mnt/nvme1','-no','SOURCE')=='/dev/mapper/centos-home'
    assert Path('/sys/module/dm_flakey').is_dir()
    assert W.stat().st_dev!=SECOND.parent.stat().st_dev
    assert not SECOND.is_symlink()
    SECOND.mkdir(mode=0o700,exist_ok=True)
    assert SECOND.resolve()==SECOND and SECOND.stat().st_uid==0
    root=A/attempt;root.mkdir()
    work=W/attempt;work.mkdir()
    bins=work/'bin';bins.mkdir()
    shutil.copytree(SRC,root/'source')
    status='FAILED'
    completed=[]
    count=1 if qualify else 60
    try:
        builds={a:link(bins,a) for a in ('STEP','ALG1-FIX')}
        save(root/'builds.json',builds)
        for d in (1,2):
            with ExitStack() as stack:
                volumes=[stack.enter_context(Image(work/f'main{d}',2048).private())]
                if d==2:
                    volumes.append(stack.enter_context(Image(SECOND/attempt,256).private()))
                for j in range(count):
                    for arm in list(builds)[::1 if j%2==0 else -1]:
                        seed=101+1000*d+j
                        row=trial(bins,root,volumes,arm,j,seed)
                        completed.append(row['name'])
                        save(root/'progress.json',dict(done=completed,active=None))
        status='COMPLETE'
    except BaseException:
        import traceback
        (root/'failure.txt').write_text(traceback.format_exc())
        raise
    finally:
        report=dict(stage='S4-block',attempt=attempt,status=status,completed=completed,
                    environment=verify(),qualification=qualify)
        save(root/'terminal.json',report)
        report['archive']=pack(root,A/(attempt+'.tar.zst'))
        save(A/(attempt+'.json'),report)
        assert report['environment']['status']=='PASS_READBACK'
if __name__=='__main__':
    assert not sys.flags.optimize
    if sys.argv[1]=='writer':
        db_writer(*sys.argv[2:5],*map(int,sys.argv[5:]))
    else:
        assert sys.argv[1] in ('qualify','full')
        execute(sys.argv[2],sys.argv[1]=='qualify')
