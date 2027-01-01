"""Private correctness fixtures. Trace generation and stock replay run in different processes."""
import os,struct,ctypes as C,subprocess as sp,sys,json,shutil,time,random,hashlib,concurrent.futures as cf
from pathlib import Path
from environment import W,A,verify
from panel import SRC,save,idle
from s0 import pack
import regression as rg
from build import sha

class Engine:
    def __init__(self,path,db='db',target=None,pmem=False):
        self.lib=C.CDLL(str(path))
        rg.lib=self.lib
        l=self.lib
        l.sqlite3_errmsg.restype=l.sqlite3_libversion.restype=l.sqlite3_column_text.restype=C.c_char_p
        l.sqlite3_column_int64.restype=C.c_int64
        l.qp_events_finish.restype=l.qp_fences.restype=l.qp_lines.restype=C.c_uint64
        self.path=Path(db).absolute()
        l.qp_vfs(os.fsencode(self.path),os.fsencode(target) if target else None,int(pmem))
    def connect(self):
        db=rg.DB(self.path,'wal')
        db.sql('pragma busy_timeout=60000')
        return db

def link(where,arm):
    p=W/'build02'/(arm+'-fdatasync')
    lib=p/'libqp.so'
    assert sha(lib)==json.loads((p/'receipt.json').read_bytes())['binary']
    name=where/(arm+'-fixture.so')
    cmd=['gcc','-O3','-march=native','-std=c11','-Wall','-Wextra','-Werror','-fPIC','-shared',
         '-I'+str(p),str(SRC/'persistence.c'),str(SRC/'pmem_wal_mapping.c'),'-L'+str(p),
         '-Wl,-rpath,'+str(p),'-lqp','-o',str(name)]
    sp.run(cmd,check=True)
    return dict(cmd=cmd,engine=sha(lib),fixture=sha(name))

def checkpoint(d,q):
    m=rg.Measure()
    rc=rg.lib.qp_step(d.db,q,C.byref(m))
    result={k:getattr(m,k) for k,_ in m._fields_}|{'rc':rc}
    assert rc==0,result
    return result

def stream(so,mode,negative,q,target):
    area=None
    if target!='-':
        area=Path(target)
        assert area.parent==Path('/mnt/pmem1_dax/oskt_4rp') and area.name.startswith('oskt_v102_')
        area.mkdir(mode=0o700)
    engine=Engine(so,target=(area/'journal.wal') if area else None,pmem=bool(area))
    d=engine.connect()
    d.sql('create table kv(k integer primary key,v integer not null,b blob);'
          'with recursive x(i) as (values(1) union all select i+1 from x where i<48)'
          'insert into kv select i,0,zeroblob(3000) from x;'
          'create table aux(k integer primary key,v integer,b blob);'
          'insert into aux select * from kv where k<=24;')
    assert d.rows('pragma wal_checkpoint(truncate)')==[('0','0','0')]
    shutil.copyfile('db','base')
    d.sql('pragma synchronous='+mode)
    l=engine.lib
    l.qp_events(b'events',negative)
    calls=[]
    for i in range(1,49):
        d.sql(f'begin immediate;update kv set v={i},b=cast(printf("%03000d",{i}) as blob) where k={i};update aux set v={i};commit')
        l.qp_ack(i)
        if i%12==0:
            for j in range(16):
                m=checkpoint(d,q)
                calls.append(m)
                if m['log']==m['done']:break
            assert m['log']==m['done']
    n=l.qp_events_finish()
    # One unique key followed by 24 shared pages per transaction. The final
    # independent key must start after the penultimate 64/256-frame step.
    assert calls[-1]['log']==12*25 and calls[-1]['before']<=11*25
    if q:assert any(m['done']<m['log'] for m in calls)
    assert d.rows('pragma integrity_check')==[('ok',)]
    d.close()
    if area:
        assert l.qp_fences()>0 and l.qp_lines()>=l.qp_fences()
        area.rmdir()
    save(Path('receipt.json'),dict(mode=mode,pmem=bool(area),lines=l.qp_lines(),fences=l.qp_fences(),omit_final_db_sync=negative,events=n,steps=calls,base_sha=sha(Path('base')),
                            events_sha=sha(Path('events')),library=sha(so),quantum=q))

def parse(file):
    with file.open('rb') as f:
        while head:=f.read(40):
            event,dev,off,n,t=struct.unpack('<5Q',head)
            data=f.read(n) if event==1 else b''
            assert dev in (0,1) and (event!=1 or len(data)==n) and event in (1,2,3,4,5,6)
            yield event,dev,off,data,t

def apply(buf,off,data):
    end=off+len(data)
    if end>len(buf):buf.extend(b'\0'*(end-len(buf)))
    buf[off:end]=data

CHECK_SQL="""pragma integrity_check;
select coalesce(max(v),0),sum(v>0),sum(
 (v!=0 and v!=k) or (v=0 and b!=zeroblob(3000)) or
 (v>0 and b!=cast(printf('%03000d',v) as blob))),count(*),(select count(*) from aux where v=(select max(v) from kv) and b=zeroblob(3000)) from kv;"""
def verify_stock(db,acked,total=48):
    p=sp.run(['/usr/bin/sqlite3','-batch','-bail',db,CHECK_SQL],capture_output=True,text=True,timeout=20)
    lines=p.stdout.splitlines()
    ok=p.returncode==0 and len(lines)==2 and lines[0]=='ok'
    seen=None
    if ok:
        peak,n,bad,rows,aux=map(int,lines[1].split('|'))
        ok=peak==n and bad==0 and aux==24 and rows==total and 0<=n<=min(acked+1,total)
        seen=n
    return dict(valid_prefix=ok,seen=seen,lost=max(acked-seen,0) if seen is not None else None,
                output=p.stdout[:300],err=p.stderr[:300],rc=p.returncode)

def offline_part(args):
    root,work,first,count,seed=args
    dest=work/str(first)
    dest.mkdir()
    events=list(parse(root/'events'))
    base=(root/'base').read_bytes()
    receipt=json.loads((root/'receipt.json').read_bytes())
    assert len(events)==receipt['events'] and sha(root/'base')==receipt['base_sha'] and sha(root/'events')==receipt['events_sha']
    full=receipt['mode']=='FULL'
    faults=0;tears=0
    file=root/f'sites-{first:05}.jsonl'
    with file.open('x') as out:
        for i in range(first,first+count):
            rng=random.Random((seed<<32)+i)
            cut=rng.randint(1,len(events))
            stable=[bytearray(base),bytearray()]
            live=[bytearray(base),bytearray()]
            ack=0;dirty=[set(),set()]
            for ev,dev,pos,b,_ in events[:cut]:
                if ev==1:
                    apply(live[dev],pos,b)
                    dirty[dev].update(range(pos//512,(pos+len(b)-1)//512+1))
                elif ev==2:
                    stable[dev]=live[dev].copy()
                    dirty[dev].clear()
                elif ev==3:
                    if len(live[dev])<pos:live[dev].extend(b'\0'*(pos-len(live[dev])))
                    del live[dev][pos:]
                elif ev==4:ack=pos
            db=dest/'probe'
            picked=[]
            hashes=[]
            for d,suffix in enumerate(('','-wal')):
                chosen=[]
                for sec in sorted(dirty[d]):
                    start=512*sec
                    if rng.getrandbits(1) and start<len(live[d]):
                        apply(stable[d],start,live[d][start:start+512])
                        chosen.append(sec)
                if len(stable[d])!=len(live[d]) and rng.getrandbits(1):
                    delta=len(live[d])-len(stable[d])
                    if delta>0:stable[d].extend(b'\0'*delta)
                    else:del stable[d][len(live[d]):]
                if 0<len(chosen)<len(dirty[d]):tears+=1
                picked.append(dict(n=len(chosen),sha=hashlib.sha256(json.dumps(chosen).encode()).hexdigest()))
                data=stable[d]
                hashes.append(hashlib.sha256(data).hexdigest())
                if data:
                    with (dest/('probe'+suffix)).open('xb') as f:f.write(data)
            v=verify_stock(db,ack)
            passed=v['valid_prefix'] and (not full or v['lost']==0)
            faults+=int(not passed)
            out.write(json.dumps(dict(i=i,seed=seed,cut=cut,ack=ack,picked=picked,hashes=hashes,
                    passed=passed,**v),separators=(',',':'))+'\n')
            for suffix in ('','-wal','-shm','-journal'):
                (dest/('probe'+suffix)).unlink(missing_ok=True)
    dest.rmdir()
    return dict(start=first,n=count,failed=faults,partial_sets=tears,sha256=sha(file))

def offline(root,work,bins,treatments,qualification=False):
    result=[]
    for i,(label,arm,q) in enumerate(treatments):
        for j,(media,mode) in enumerate((m,s) for m in ('nvme','dax') for s in ('FULL','NORMAL')):
            for negative in ([0,1] if mode=='FULL' else [0]):
                key=f'{label}-{media}-{mode}-{negative}'
                target=Path('/mnt/pmem1_dax/oskt_4rp')/('oskt_v102_'+root.name+'_'+key) if media=='dax' else '-'
                case=root/key; case.mkdir()
                temp=work/key; temp.mkdir()
                idle(root/(key+'.quiet.jsonl'))
                sp.run([sys.executable,Path(__file__).resolve(),'stream',bins/(arm+'-fixture.so'),mode,str(negative),str(q),target],
                       cwd=case,check=True)
                assert not (case/'db-wal').exists()
                (case/'db').unlink()
                count=100 if qualification else 1000 if negative else 5000
                size=10 if qualification else 100
                seed=101+(j%2)*2
                jobs=[(case,temp,k,size,seed) for k in range(0,count,size)]
                with cf.ProcessPoolExecutor(10) as pool:items=list(pool.map(offline_part,jobs))
                assert sum(r['n'] for r in items)==count and sum(r['partial_sets'] for r in items)>0
                fail=sum(r['failed'] for r in items)
                entry=dict(label=label,engine=arm,q=q,media=media,case=key,n=count,negative=negative,mode=mode,
                           failures=fail,pass_gate=fail>=count//10 if negative else fail==0,batches=items)
                result.append(entry)
                save(root/'offline.json',result)
                print(key,count,fail,flush=True)
                if not entry['pass_gate']:raise ValueError('durability '+key)
    return result

def liveness(so,db,target,pmem,q):
    db=Path(db)
    eng=Engine(so,db,target if target!='-' else None,pmem)
    anchor=eng.connect()
    anchor.sql("create table kv(k integer primary key,v integer,b blob);"
               "with recursive x(i) as (values(1) union all select i+1 from x where i<1200)"
               "insert into kv select i,0,zeroblob(3000) from x;")
    assert anchor.rows('pragma wal_checkpoint(truncate)')==[('0','0','0')]
    anchor.sql('update kv set v=1')
    anchor.sql('create table ack(p integer,i integer,primary key(p,i))')
    # Independent process attachments via exec. No inherited SQLite connection.
    children=[]
    script=Path(__file__).resolve()
    try:
        for i in range(7):
            p=sp.Popen([sys.executable,script,'worker',so,db,target,str(pmem),str(i)],stdin=sp.PIPE,stdout=sp.PIPE,text=True)
            children.append(p)
        for p in children:assert p.stdout.readline().strip()=='READY'
        for p in children:p.stdin.write('A\n');p.stdin.flush()
        for p in children:assert p.stdout.readline().strip()=='FIRST'
        with sp.Popen([sys.executable,script,'stopper',so,db,target,str(pmem),str(q)],stdin=sp.PIPE,stdout=sp.PIPE,text=True) as cp:
            assert cp.stdout.readline().strip()=='BOUNDARY'
            t=time.monotonic_ns()
            cp.kill()
            assert cp.wait()==-9
        for p in children:p.stdin.write('B\n');p.stdin.flush()
        spans=[]
        for p in children:
            spans.append(json.loads(p.stdout.readline()))
            assert p.wait(timeout=90)==0
        assert all(len(ts)==64 and ts[31]<t<ts[32] for ts in spans)
        assert anchor.rows('select p,i from ack order by p,i')==[(str(p),str(i)) for p in range(7) for i in range(64)]
        assert anchor.rows('select count(*) from kv where v=1')==[('1200',)]
        calls=[]
        for _ in range(200):
            m=checkpoint(anchor,q)
            calls.append(m)
            if m['done']==m['log']:break
        assert calls[0]['log']>0 and m['log']==m['done']
        assert anchor.rows('pragma integrity_check')==[('ok',)]
        anchor.close()
        save(Path('liveness.json'),dict(transactions=spans,cut_ns=t,steps=calls,active=7,integrity='ok',
             remaining=m['log']-m['done'],lines=eng.lib.qp_lines(),fences=eng.lib.qp_fences()))
    finally:
        for p in children:
            if p.poll() is None:p.stdin.close();p.wait(timeout=90)
def worker(so,db,target,pmem,num,stop):
    eng=Engine(so,db,target if target!='-' else None,pmem)
    d=eng.connect()
    d.sql('select count(*) from ack')
    if stop:
        eng.lib.qp_trip(1,3)
        checkpoint(d,num)
        raise RuntimeError('no boundary')
    ts=[]
    for i in range(64):
        if i in (0,32):
            print('READY' if not i else 'FIRST',flush=True)
            assert input()==('B' if i else 'A')
        d.sql(f'insert into ack values({num},{i})')
        ts.append(time.monotonic_ns())
    d.close()
    print(json.dumps(ts),flush=True)

def test(attempt,mode,treatments):
    root=A/attempt;root.mkdir()
    work=W/attempt;work.mkdir()
    bins=work/'bin';bins.mkdir()
    shutil.copytree(SRC,root/'source')
    status='FAILED'
    try:
        builds={a:link(bins,a) for a in sorted(set(a for _,a,_ in treatments))}
        save(root/'builds.json',builds)
        assert verify()['status']=='PASS_READBACK'
        if len(treatments)>2:shutil.copyfile(W/'POLICY.json',root/'POLICY.json')
        save(root/'plan.json',treatments)
        for label,arm,q in treatments:
            for pm in (0,1):
                key=label+'-live-'+str(pm)
                folder=work/key;folder.mkdir()
                target='-'
                if pm:
                    area=Path('/mnt/pmem1_dax/oskt_4rp')/('oskt_v102_'+attempt+'_'+label)
                    area.mkdir()
                    target=area/'journal.wal'
                idle(root/(key+'.quiet.jsonl'))
                sp.run([sys.executable,Path(__file__).resolve(),'live',bins/(arm+'-fixture.so'),folder/'db',
                        target,str(pm),str(q)],cwd=folder,check=True)
                data=json.loads((folder/'liveness.json').read_bytes())
                assert data['remaining']==0 and data['integrity']=='ok'
                if pm:
                    assert data['lines'] and data['fences']
                    area.rmdir()
                save(root/(key+'.json'),data)
        offline(root,work,bins,treatments,mode=='qualify')
        status='COMPLETE'
    except BaseException:
        import traceback
        (root/'failure.txt').write_text(traceback.format_exc())
        raise
    finally:
        report=dict(stage='S4-offline',attempt=attempt,status=status,environment=verify(),mode=mode)
        save(root/'terminal.json',report)
        report['archive']=pack(root,A/(attempt+'.tar.zst'))
        save(A/(attempt+'.json'),report)
        assert report['environment']['status']=='PASS_READBACK'
if __name__=='__main__':
    assert not sys.flags.optimize
    mode=sys.argv[1]
    if mode=='stream':stream(Path(sys.argv[2]),sys.argv[3],int(sys.argv[4]),int(sys.argv[5]),sys.argv[6])
    elif mode in ('worker','stopper'):
        worker(sys.argv[2],sys.argv[3],sys.argv[4],int(sys.argv[5]),int(sys.argv[6]),mode=='stopper')
    elif mode=='live':
        liveness(sys.argv[2],sys.argv[3],sys.argv[4],int(sys.argv[5]),int(sys.argv[6]))
    elif mode in ('qualify','full'):
        treatments=[('STEP','STEP',256),('ALG1-FIX','ALG1-FIX',256)]
        if len(sys.argv)>3:
            from formal import policy as frozen_policy
            policy=frozen_policy()
            assert json.loads(Path(sys.argv[3]).read_bytes())==policy
            treatments.extend([('ADAPT-Q'+str(q),policy['engine'],q) for q in sorted({int(k) for k in policy['budget_ns']}|{0})])
        test(sys.argv[2],mode,treatments)
    else: raise ValueError(mode)
