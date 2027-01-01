"""Offline replay. Never import engine, workload or planner. Requires raw zstd archive."""
import csv,hashlib,io,itertools,json,math,random,statistics as st,subprocess as sp,sys,tarfile
from pathlib import Path,PurePosixPath

NS=10**9
GATE=(101,103,107)
HELD=(607,709,811,919,1009,1103,1201,1301)

def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def quant(a,q=.99):
    v=sorted(a)
    if not v:return None
    pos=(len(v)-1)*q
    i=int(pos)
    return v[i]+(pos-i)*(v[min(i+1,len(v)-1)]-v[i])
def records(b):
    for row in csv.DictReader(io.StringIO(b.decode())):
        yield {k:int(v) for k,v in row.items()}
def replay(raw):
    load=lambda f:json.loads(raw[f])
    spec=load('cell.json')
    e=spec['env']
    ctl=load('control.json')
    for k,v in load('manifest.json').items():
        assert len(raw[k])==v['size'] and hashlib.sha256(raw[k]).hexdigest()==v['sha'],k
    assert set(raw)==set(load('manifest.json'))|{'manifest.json'}
    cold=load('cold.json')
    assert cold['resident_pages']==0 and cold['bytes']>=e['ROWS']*4096
    w=json.loads(raw['quiet.jsonl'].splitlines()[-1])
    assert w['elapsed_ns']>=10*NS and 0<=w['bytes']<1048576
    assert ctl['rc']==0 and ctl['cg']['memory.swap.max']=='0' and int(ctl['cg']['memory.high'])==spec['high']
    assert int(ctl['cg']['memory.swap.peak'])==0
    summary=load('completed.json')
    assert summary['integrity']=='ok'
    assert summary['passive_residual']==0 or e['WAL2']
    a=list(records(raw['requests.csv']))
    a.sort(key=lambda r:r['i'])
    pins=list(records(raw['pins.csv']))
    steps=list(records(raw['steps.csv']))
    seed=e['SEED']
    assert e['OFFSET_NS']==random.Random(seed).randrange(5000000001) or (spec['id'].startswith(('smoke-','verify-')) and e['OFFSET_NS']==0)
    assert len(pins)==e['PINS']
    assert summary['changes']==3*len(a)
    duration=(5+len(pins)*(e['HOLD']+5))*NS+e['OFFSET_NS']
    assert len(a)==summary['requests']==math.ceil(duration*e['RATE']/NS)
    t=summary['origin']
    next_pin=t+5*NS+e['OFFSET_NS']
    for p in pins:
        assert p['planned']==next_pin<=p['acquired']
        assert p['released']>=p['release_start']>=p['acquired']+e['HOLD']*NS
        assert bool(p['scanned'])==bool(e['ACTIVE'])
        next_pin=p['released']+5*NS
    for i,r in enumerate(a):
        assert r['i']==i and r['planned']==t+i*NS//e['RATE']
        assert r['planned']<=r['dispatch']<=r['start']<=r['commit']<=r['end']<=r['closed']<=summary['completed']
        assert r['log']>0 or (e['WAL2']==1 and r['log']==-1)
    if e['PROCESSES']:
        assert len(set(r['pid'] for r in a))>1
    else: assert len(set(r['pid'] for r in a))==1
    live=[s for s in steps if s['mode']!=2]
    for s in steps:
        assert s['rc'] in [0,5] and s['end']>=s['start']
        assert s['limit']==e['Q']
        assert s['end']-s['start']>=s['scan']+s['rw']+s['sync']
        if s['mode']!=2:assert s['mode']==int(bool(e['CADENCE']))
    if not e['CADENCE']:
        if e['WAL2']:
            assert summary['lib'].startswith('3.') and len(live)>0
            assert any(r['log']==-1 for r in a)
        assert len(live)==sum(r['log']>=e['THRESHOLD'] for r in a)
    if e['CADENCE']:
        ticks=list(records(raw['polls.csv']))
        assert all((x['planned']-t)%(e['CADENCE']*10**6)==0 for x in ticks)
        assert len(live)==sum(x['rc']==0 and x['log']>=e['THRESHOLD'] and x['done']<x['log'] for x in ticks)
    def arr(r):return (r['end']-r['planned'])/1e6
    release=[[arr(r) for r in a if p['released']<=r['planned']<p['released']+2*NS] for p in pins]
    assert all(len(v)==2*e['RATE'] for v in release),[len(v) for v in release]
    no_reader=[arr(r) for r in a if not any(p['acquired']<=r['planned']<p['released']+2*NS for p in pins)]
    per_pin=[quant(v) for v in release]
    post=st.median(per_pin)
    arrival=[arr(r) for r in a]
    service=[(r['end']-r['commit'])/1e6 for r in a]
    def costs(ss):
        return dict(n=len(ss),advanced=sum(s['done']>s['before'] for s in ss),
          mean_step_ns=st.mean(s['end']-s['start'] for s in ss) if ss else None,
          mean_advancing_ns=st.mean(s['end']-s['start'] for s in ss if s['done']>s['before']) if any(s['done']>s['before'] for s in ss) else None,
          **{k:sum(s[k] for s in ss) for k in ['scan','rw','sync','lock_ns','pages','syncs','asyncs','oversized']})
    advancing=[s for s in live if s['log']-s['before']>1024 and s['done']>s['before'] and s['mode']==0]
    covered=[]
    if advancing:
        # Both sorted streams have a single writer. Include inline work in service.
        i=0
        for s in advancing:
            while i<len(a) and a[i]['end']<s['end']:i+=1
            if i<len(a) and a[i]['start']<=s['start']<=s['end']<=a[i]['end']:
                covered.append(a[i]['end']-a[i]['start'])
    count=len(a)
    return dict(**spec,n=count,drain_service_ns=st.mean(covered) if covered else None,elapsed_ns=summary['completed']-t,rate=count*NS/(summary['completed']-t),
        per_pin_arrival_p99_ms=per_pin,post_p99_ms=post,noreader_p99_ms=quant(no_reader),
        m1_ratio=post/quant(no_reader),arrival_p99_ms=quant(arrival),arrival_p999_ms=quant(arrival,.999),
        commit_p50_ms=quant(service,.5),commit_p99_ms=quant(service),
        base_mean_ns=(sum(r['end']-r['start'] for r in a)-sum(s['end']-s['start'] for s in live if not s['mode']))/count,
        costs=costs(live),large=costs([s for s in live if s['log']-s['before']>1024]),
        cleanup=costs([s for s in steps if s['mode']==2]),scanned=sum(p['scanned'] for p in pins),
        main_device_interval_write_bytes=512*(ctl['after'][6]-ctl['before'][6]),
        manifest=hashlib.sha256(raw['manifest.json']).hexdigest())


def check(path,out):
    from cut_replay import sealed
    files,arc=sealed(path.parent,path.name)
    result=json.loads(files['terminal.json'])
    assert result['environment']['status']=='PASS_READBACK' and result['status']=='COMPLETE'
    cells=json.loads(files['plan.json'])
    assert result['completed']==[c['id'] for c in cells]
    out.mkdir()
    for c in cells:
        raw={k.split('/',1)[1]:v for k,v in files.items() if k.startswith(c['id']+'/')}
        assert json.loads(raw['cell.json'])==c
        r=replay(raw)
        ctl=json.loads(raw['control.json'])
        assert int(ctl['cg']['memory.max'])==6<<30 and r['high']==3<<30
        mem={k:int(v) for k,v in (x.split() for x in ctl['cg']['memory.stat'].splitlines())}
        r.update(memory_max=6<<30,file=mem['file'],refault=mem['workingset_refault_file'],
            sectors_read=ctl['after'][2]-ctl['before'][2],sectors_written=ctl['after'][6]-ctl['before'][6],
            written_pages=r['costs']['pages']+r['cleanup']['pages'],archive=arc)
        (out/(c['id']+'.json')).write_text(json.dumps(r,indent=2)+'\n')
    print(path.name,len(cells),flush=True)
if __name__=='__main__':check(*map(Path,sys.argv[1:]))
