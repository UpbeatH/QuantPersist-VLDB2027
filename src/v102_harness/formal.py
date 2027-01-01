"""Sealed rate selection and held-out design. No pin-state inputs."""
import os,time,json,contextlib,shutil,random,math
from pathlib import Path
from environment import W,A,read
from build import sha
from panel import save,GATE,TEST
from block_trace import record

def policy():
    p=W/'POLICY.json'
    assert sha(p)==os.environ['POLICY_SHA256']
    return json.loads(p.read_bytes())
def choose(pol,rate):
    if rate>=pol['switch_tps']:return 0
    for q in (256,64):
        if str(q) in pol['budget_ns'] and pol['budget_ns'][str(q)]*rate<pol['eta']*1e9:return q
    return 0
def make_policy(prediction,sweep):
    costs=prediction['costs'];engine=prediction['selected']
    boundary=sweep['measured']
    assert boundary and engine==sweep['selected']
    limits={str(q):sum(costs[f'{engine}-{q}'][k] for k in ['s_ns','c_ns']) for q in (64,256) if f'{engine}-{q}' in costs}
    # Defer above measured stability and never apply a step whose predicted cost exceeds the safety budget.
    return dict(engine=engine,q=256,switch_tps=boundary['estimate'],eta=.9,budget_ns=limits)
def plan(stage):
    pol=policy()
    chosen=pol['engine']
    rate0=pol['switch_tps']
    cells=[]
    def add(seed,tag,engine='STOCK',q=0,rate=200,cad=0,threshold=64,procs=0,pins=1,hold=10,scale=4,media='single',active=0,sync='fdatasync',wbt=2000):
        cells.append(dict(id=f'{stage}-{seed}-{tag}',engine=engine,sync=sync,media=media,wbt=wbt,
          env=dict(SEED=seed,RATE=rate,CADENCE=cad,PROCESSES=procs,THRESHOLD=threshold,Q=q,ACTIVE=active,
                   OFFSET_NS=random.Random(seed).randrange(5000000001),PINS=pins,HOLD=hold,ROWS=scale*262144,
                   WAL2=int(engine=='wal2')),high=scale*192<<20))
    def group(seed,tags,rate,scale,media='single',procs=0,hold=10,pins=6):
        arms={'STOCK-1000':('STOCK',0,0,1000),'STOCK-64':('STOCK',0,0,64),
              'B12':('STOCK',0,12,64),'wal2':('wal2',0,0,64),
              'fixed':(chosen,256,0,64),'ADAPT':(chosen,choose(pol,rate),0,64)}
        order=list(tags)
        random.Random(f'{seed}:{scale}:{rate}:{hold}:{procs}:{media}').shuffle(order)
        for tag in order:
            eng,q,cad,th=arms[tag]
            add(seed,f'{scale}G-{media}-{procs}c-{hold}s-{rate}-{tag}',eng,q,rate,cad,th,procs,pins,hold,scale,media,int(procs>0))
    if stage=='S5qual':
        add(101,'trace',chosen,256,100,12,media='dual',hold=1)
        add(101,'sensitivity','STOCK',0,100,4,media='dual',wbt=1200,hold=1,sync='fsync')
        for c in cells:c['id']=c['id'].replace('S5qual-','S5-qual-')
    elif stage=='S6qual':
        for media in ('single','dual','dax'):
            for arm in ['wal2',chosen]:
                add(101,media+'-'+arm,arm,0 if arm=='wal2' else 256,100,media=media,hold=1)
        for arm in ['wal2',chosen]:
            add(101,'short-'+arm,arm,0 if arm=='wal2' else 256,100,procs=16,active=1,hold=1)
    elif stage=='S3A':
        for seed in GATE:
            for factor in (.5,.75,1.25,2):
                rate=round(rate0*factor)
                add(seed,f'{rate}-ADAPT',chosen,choose(pol,rate),rate)
        assert len(cells)==12
    elif stage=='S5':
        for i,seed in enumerate(TEST):
            for cad in [4,12,50]:
                for sync in ('fsync','fdatasync')[::1 if i%2 else -1]:
                    for a in ['STOCK','BOUND',chosen][::1 if i%2 else -1]:
                        add(seed,f'{a}-{cad}-{sync}',a,0 if a=='STOCK' else 256,250,cad,media='dual',sync=sync)
            for wbt in [2000,1200][::1 if i%2 else -1]:
                for a in ['STOCK','ALG1-FIX'][::1 if i%2 else -1]:
                    add(seed,f'{a}-wbt{wbt}',a,0 if a=='STOCK' else 256,250,12,media='dual',wbt=wbt)
        assert len(cells)==176
    elif stage=='S6A':
        for m in ['single','dual','dax']:
            rates=[round(f*rate0) for f in ([.5,1] if pol['skip_double'] else [.5,1,2])]
            if m=='single' and 200 not in rates:rates.append(200)
            for rate in rates:
                for seed in TEST:
                    group(seed,['STOCK-1000','STOCK-64','B12','wal2','fixed','ADAPT'],rate,16,m)
    elif stage=='S6B':
        for scale in (4,16):
            for n in (1,4,16):
                for seed in TEST:
                    group(seed,['STOCK-1000','STOCK-64','wal2','ADAPT'],200,scale,procs=n)
    elif stage=='S6C':
        for scale,hold,pins in [(16,10,6),(16,60,4),(16,180,2),(32,10,6)]:
            for seed in TEST:
                group(seed,['STOCK-1000','wal2','ADAPT'],200,scale,hold=hold,pins=pins)
    else:raise ValueError(stage)
    assert len({c['id'] for c in cells})==len(cells)
    return cells

def template(rows):
    if rows==1048576:
        from panel import T4
        return T4
    assert rows in (4194304,8388608)
    path=W/f'template_{rows}.sqlite'
    if not path.exists():
        import sqlite3
        private=path.with_suffix('.new')
        assert not private.exists()
        db=sqlite3.connect(private)
        db.execute('pragma page_size=4096')
        db.execute('create table kv(id integer primary key,version integer not null,payload blob not null)')
        for i in range(0,rows,16384):
            db.execute('with recursive a(i) as (values(?) union all select i+1 from a where i<?) insert into kv select i,0,zeroblob(3960) from a',(i,i+16383))
        db.commit()
        assert db.execute('pragma integrity_check').fetchall()==[('ok',)]
        assert db.execute('select count(*) from kv').fetchone()==(rows,)
        db.close()
        private.rename(path)
    return path
@contextlib.contextmanager
def setup(db,env,out,c):
    with contextlib.ExitStack() as stack:
        m=c.get('media','single')
        if m!='single':
            folder=Path('/mnt/nvme1/oskt_v102_work' if m=='dual' else '/mnt/pmem1_dax/oskt_4rp')
            folder.mkdir(mode=0o700,exist_ok=True)
            assert folder.resolve()==folder and db.stat().st_dev!=folder.stat().st_dev
            assert shutil.disk_usage(folder).free>=2<<30
            scratch=folder/('oskt_v102_'+out.parent.name+'_'+c['id'])
            scratch.mkdir(mode=0o700)
            log=scratch/'journal.wal'
            env.update(WAL_TARGET=str(log),PMEM=str(int(m=='dax')))
            save(out/'placement.json',dict(db=str(db),target=str(log),device=folder.stat().st_dev,main=db.stat().st_dev))
        wbt=c.get('wbt',2000)
        if wbt!=2000:
            for i in range(2):
                path=Path(f'/sys/block/nvme{i}n1/queue/wbt_lat_usec')
                assert int(read(path))==2000
                def reset(p):
                    assert int(read(p))==wbt
                    p.write_text('2000')
                    assert int(read(p))==2000
                path.write_text(str(wbt))
                stack.callback(reset,path)
                assert int(read(path))==wbt
        if c['id'].startswith('S5-'):stack.enter_context(record(db,out))
        save(out/'wbt.json',[int(read(f'/sys/block/nvme{i}n1/queue/wbt_lat_usec')) for i in range(2)])
        yield
        if m!='single':
            for p in (log,Path(str(log)+'2')):
                if p.exists():
                    assert p.is_file() and not p.is_symlink()
                    p.unlink()
            scratch.rmdir()
