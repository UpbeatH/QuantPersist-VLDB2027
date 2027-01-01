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

def m2(rows):
    def pick(label,arm):
        return [next(r for r in rows if r['id']==f'S2-{s}-{label}-{arm}') for s in GATE]
    def vector(label,arm):
        v=pick(label,arm)
        return [[r['post_p99_ms'],r['commit_p99_ms'],r['costs']['pages'],r['costs']['syncs']] for r in v]
    def ratios(a,b):
        return [st.geometric_mean(x/y for x,y in zip(xs,ys)) for xs,ys in zip(zip(*a),zip(*b))]
    all_arms=['STOCK','BOUND','BOUND+SYNC','STEP','STEP-A','ALG1-FIX']
    results={}
    for label in ('A-200-q256','A-800-q256','B12-250-q256','A-200-q64'):
        arms=all_arms if label.endswith('256') else ['STEP','ALG1-FIX']
        results[label]={}
        for arm in arms:
            group=pick(label,arm)
            for r in group:
                e=r['env']
                assert r['engine']==arm and e['SEED'] in GATE and e['THRESHOLD']==64
                assert e['CADENCE']==(12 if label.startswith('B') else 0)
                assert e['RATE']==int(label.split('-')[1])
                assert e['Q']==(0 if arm=='STOCK' else int(label.split('q')[1]))
            results[label][arm]=vector(label,arm)
    low=results['A-200-q256']
    v=ratios(low['STEP'],low['ALG1-FIX'])
    fast=st.geometric_mean(x['costs']['mean_step_ns']/y['costs']['mean_step_ns']
                  for x,y in zip(pick('A-800-q256','STEP'),pick('A-800-q256','ALG1-FIX')))
    within=max(v)<=1.10 and fast<=1.15
    selected='STEP' if within and v[0]<1 else 'ALG1-FIX'
    # Async path is eligible only on strict simultaneous improvement across scenes and endpoints.
    async_vs_step={k:ratios(d['STEP-A'],d['STEP']) for k,d in results.items() if 'STEP-A' in d}
    if selected=='STEP' and all(max(d)<1 for d in async_vs_step.values()):selected='STEP-A'
    # Count advancing operations only. Estimate per-transaction service excluding inline checkpoints.
    costs={}
    for q in (64,256):
        for arm in ('STEP','ALG1-FIX') if q==64 else ('STEP','STEP-A','ALG1-FIX'):
            rows_q=pick('A-200-q'+str(q),arm)
            s=st.mean(r['base_mean_ns'] for r in rows_q)
            c=st.mean(r['large']['mean_advancing_ns'] for r in rows_q)
            costs[f'{arm}-{q}']=dict(s_ns=s,c_ns=c,boundary_tps=NS/(s+c))
    return dict(vectors=results,order=['post_p99_ms','commit_p99_ms','pages','syncs'],
                ratio_step_alg1fix=v,ratio_800_mean_step=fast,step_within_gate=within,
                selected=selected,async_vs_step=async_vs_step,prediction=costs)


def m3(rows,prediction):
    rates=[50,100,200,300,400,600,800,1200,1600]
    chosen=prediction['selected']
    if chosen not in ('ALG1-FIX','STEP'):raise ValueError('require dedicated STEP-A sweep')
    forecast=prediction['costs'][chosen+'-256']['boundary_tps']
    results=[]
    for rate in rates:
        groups={}
        for a in ['STOCK-1000','STOCK-64','ALG1-FIX','STEP','B12']:
            group=[next(r for r in rows if r['id']==f'S3-{s}-{rate}-{a}') for s in GATE]
            for r in group:
                e=r['env']
                assert e['THRESHOLD']==(1000 if a=='STOCK-1000' else 64)
                assert e['CADENCE']==(12 if a=='B12' else 0)
                assert r['engine']==('STOCK' if a.startswith('STOCK') or a=='B12' else a)
                assert e['RATE']==rate and e['Q']==(0 if r['engine']=='STOCK' else 256)
            groups[a]=dict(p99=[r['post_p99_ms'] for r in group],
                drain_service=[r['drain_service_ns'] for r in group],throughput=[r['rate'] for r in group])
        def compare(k):
            return st.geometric_mean(x/y for x,y in zip(groups[chosen]['p99'],groups[k]['p99']))
        loads=[x*rate/1e9 for x in groups[chosen]['drain_service'] if x is not None]
        results.append(dict(rate=rate,arms=groups,ratio_1000=compare('STOCK-1000'),ratio_64=compare('STOCK-64'),
            utilization=st.median(loads) if len(loads)==3 else None))
    def crossing(key):
        for x,y in zip(results,results[1:]):
            if x[key] is not None and y[key] is not None and x[key]<1<=y[key]:
                return dict(low=x['rate'],high=y['rate'],estimate=x['rate']+(y['rate']-x['rate'])*(1-x[key])/(y[key]-x[key]))
    limit=crossing('utilization')
    error=abs(forecast/limit['estimate']-1) if limit else None
    return dict(selected=chosen,forecast=forecast,measured=limit,relative_error=error,accepted=(error is not None and error<=.25),
        latency_vs_1000=crossing('ratio_1000'),latency_vs_64=crossing('ratio_64'),by_rate=results)

def attribution(raw):
    import bisect
    r=json.loads(raw['ranges.json'])
    t=json.loads(raw['completed.json'])
    import re
    data=raw['journal_stat.txt'].decode()
    assert 'Inode: 8 ' in data
    ext=re.findall(r'\((\d+)(?:-(\d+))?\):(\d+)(?:-(\d+))?',data)
    sectors=r['block']//512
    assert r['journal']==sorted([[r['offset']+int(x)*sectors,r['offset']+(int(y or x)+1)*sectors] for _,_,x,y in ext])
    assert sum(y-x for x,y in r['journal'])*512==int(re.search(r'\bSize:\s*(\d+)',data)[1])
    assert sum(y-x for x,y in r['db'])*512>=json.loads(raw['cold.json'])['bytes']
    intervals=sorted((x,y,key) for key in ('db','journal') for x,y in r[key])
    assert all(a[1]<=b[0] for a,b in zip(intervals,intervals[1:]))
    starts=[a[0] for a in intervals]
    count=0
    expected=None
    assert not 'lost' in raw['trace.err'].decode().lower()
    assert b'READY ' in raw['issues.txt'] and b'END ' in raw['issues.txt']
    values={k:0 for k in ['db','journal','other','all']}
    for line in raw['issues.txt'].decode().splitlines():
        if line.startswith('@count:'):
            expected=int(line.split()[-1])
            continue
        if not line[0:1].isdigit():continue
        stamp,sector,n=map(int,line.split()[:3])
        count+=1
        if not t['origin']<=stamp<t['drained']:continue
        values['all']+=n*512
        i=max(0,bisect.bisect_right(starts,sector)-1)
        while i<len(starts) and starts[i]<sector+n:
            x,y,k=intervals[i]
            values[k]+=512*max(0,min(y,sector+n)-max(x,sector))
            i+=1
    assert count==expected and values['all']>0 and values['db']>0,(count,expected,values)
    values['other']=values['all']-values['db']-values['journal']
    assert values['other']>=0
    return values

def pair(a,b):
    seedvals=[math.log(x/y) for x,y in zip(a,b,strict=True)]
    assert len(seedvals)==8
    avg=st.mean(seedvals)
    null=[st.mean(x*y for x,y in zip(seedvals,signs)) for signs in itertools.product([-1,1],repeat=8)]
    rng=random.Random(101)
    dist=sorted(math.exp(st.mean(rng.choices(seedvals,k=8))) for _ in range(10000))
    return dict(ratio=math.exp(avg),a=a,b=b,p=sum(abs(x)>=abs(avg)-1e-14 for x in null)/len(null),
                ci95=[quant(dist,.025),quant(dist,.975)])
def submission(rows,stage):
    by={}
    for row in rows:
        key=row['id'].split('-',2)[2]
        seed=row['env']['SEED']
        assert seed in HELD
        assert seed not in by.setdefault(key,{})
        by[key][seed]=row
    pairs={}
    missing=[]
    for name,arms in by.items():
        if sorted(arms)!=list(HELD):
            missing.append(name)
            continue
        if stage=='S5':
            candidate=arms[HELD[0]]['engine']
            assert name.startswith(candidate+'-')
            target='STOCK'+name[len(candidate):]
            keys=['post_p99_ms','commit_p99_ms','write_db','write_journal','write_all']
        else:
            if name.endswith('STOCK-1000'):continue
            prefix=name.rsplit('-',1)[0]
            if name.endswith('STOCK-64'):prefix=prefix.rsplit('-',1)[0]
            target=prefix+'-STOCK-1000'
            keys=['post_p99_ms','commit_p99_ms','arrival_p999_ms','rate']
        if target==name:continue
        if sorted(by.get(target,{}))!=list(HELD):
            missing.append(name+' vs '+target);continue
        for k in keys:
            a,b=[[v[s][k] for s in HELD] for v in (arms,by[target])]
            pairs[name+' vs '+target+' '+k]=pair(a,b) if min(a+b)>0 else dict(a=a,b=b,ratio=None)
    if stage=='S5':
        # Compare sync builds and bound-vs-selected within each matched stratum.
        for name,arms in by.items():
            if name.endswith('-fsync'):
                twin=name[:-len('fsync')]+'fdatasync'
                sync_bytes=[]
                for s in HELD:
                    f,d=arms[s],by[twin][s]
                    a,b=[row['costs']['syncs']+row['cleanup']['syncs'] for row in [f,d]]
                    assert a>0 and b>0
                    sync_bytes.append(f['write_journal']/a-d['write_journal']/b)
                pairs[name+' minus '+twin+' journal bytes per db sync']=dict(values=sync_bytes,median=st.median(sync_bytes))
            if name.startswith('BOUND-'):
                candidate=next(k for k in by if k.endswith(name[5:]) and k.split('-')[0] not in ['BOUND','STOCK'])
                for metric in ['write_db','write_journal','write_all']:
                    a,b=[[v[s][metric] for s in HELD] for v in (arms,by[candidate])]
                    pairs[name+' vs '+candidate+' '+metric]=pair(a,b) if min(a+b)>0 else dict(a=a,b=b,ratio=None)
    return dict(pairs=pairs,incomplete=missing)

def m1(rows):
    out={}
    for kind in ('idle','scan'):
        for tag in ['A','B4','B12','B50','C']:
            group=[next(r for r in rows if r['id']==f'S1-{seed}-{tag}-{kind}') for seed in GATE]
            for r in group:
                e=r['env']
                assert (e['RATE'],e['THRESHOLD'],e['PINS'],e['HOLD'],e['ACTIVE'])==(200,1000,6,10,int(kind=='scan'))
                assert e['PROCESSES']==int(tag=='C') and e['CADENCE']==(int(tag[1:]) if tag[0]=='B' else 0)
                assert r['engine']=='STOCK' and r['sync']=='fdatasync' and r['high']==768<<20
            values=[r['m1_ratio'] for r in group]
            out[tag+'-'+kind]=dict(seeds=values,median=st.median(values),
                median_post_ms=st.median(r['post_p99_ms'] for r in group),
                median_baseline_ms=st.median(r['noreader_p99_ms'] for r in group))
    return dict(ratios=out,admit=[k for k,v in out.items() if k[0] in 'AC' and v['median']>=5],
                background_below_2=[k for k,v in out.items() if k.startswith('B') and v['median']<2])

def main(path,out,*,approved=None,policy_sha=None,queue_sha=None):
    assert not sys.flags.optimize
    out.mkdir()
    (out/'rows').mkdir()
    index=json.loads(path.with_name(path.name.split('.')[0]+'.json').read_bytes())
    assert path.stat().st_size==index['archive']['bytes'] and digest(path)==index['archive']['sha256']
    files={}
    with sp.Popen(['zstd','-dc',path],stdout=sp.PIPE) as proc:
        with tarfile.open(fileobj=proc.stdout,mode='r|') as ar:
            for m in ar:
                if m.isdir():continue
                p=PurePosixPath(m.name)
                assert m.isfile() and not p.is_absolute() and '..' not in p.parts
                fields=files.setdefault(str(p.parent),{})
                assert p.name not in fields
                fields[p.name]=ar.extractfile(m).read()
        proc.stdout.read()
        assert not proc.wait()
    terminal=json.loads(files['.']['terminal.json'])
    assert all(terminal[k]==index[k] for k in terminal)
    assert terminal['status']=='COMPLETE' and terminal['environment']['status']=='PASS_READBACK'
    plan=json.loads(files['.']['plan.json'])
    assert [c['id'] for c in plan]==index['completed'] and len(plan)==index['planned']
    if policy_sha and index['stage'] in ('S3A','S5','S6A','S6B','S6C'):
        assert hashlib.sha256(files['.']['POLICY.json']).hexdigest()==policy_sha
    if index['stage'] in ('S6A','S6B','S6C'):
        if queue_sha:assert hashlib.sha256(files['.']['S6_QUEUE.json']).hexdigest()==queue_sha
        queue=json.loads(files['.']['S6_QUEUE.json'])
        group_name=index['attempt']
        if group_name=='s6b_16c_supp':
            assert index['standalone'] is True and index['stage']=='S6B' and index['origin_design']=='s6bg13'
            assert path.name=='s6b_16c_supp.tar.zst' and len(plan)==32
            assert index['directive_sha256']=='7d391bd0484cdd12d4fa72325bfe9c67e95902bf9669f2a4ab1bb7931fedcf2d'
            assert hashlib.sha256(files['.']['S6_QUEUE.json']).hexdigest()=='783cec4cfd3dac9d1999ac565cfb3baa474af96b838cd7e4ccb54d2b174464d3'
            inp=files['inputs']
            seal=json.loads(inp['seal.json'])
            assert seal['remote']==seal['tracking']==seal['local']==index['main_seal']
            assert hashlib.sha256(inp['S0.json']).hexdigest()=='a9897a2ff7f2f0ece1005e31531f8b28453997b9a316fd85d5a3b35a6e038484'
            assert json.loads(inp['baseline.json'])==terminal['environment']['observed']
            for name in ['POST_CLEANUP.json','LOCK_RELEASE.json','NOT_MEASURED.json','FINAL_REPLAY.json']:
                assert hashlib.sha256(inp[name]).hexdigest()==seal[name]
            assert json.loads(inp['FINAL_REPLAY.json'])['s6_groups']==['s6ag01','s6ag02','s6ag03']
            group_name=index['origin_design']
            assert [r['id'] for r in json.loads(inp['NOT_MEASURED.json']) if r['group']==group_name and r['status']=='NOT_MEASURED']==index['completed']
            approved=json.loads(inp['S0.json'])['builds']
            for c in plan:
                e=c['env']
                assert (e['PROCESSES'],e['ROWS'],e['ACTIVE'],e['RATE'],e['HOLD'],e['PINS'],c['media'])==(16,1048576,1,200,10,6,'single')
        group=next(t for t in queue['groups'] if t['name']==group_name)
        assert group['plan']==plan and queue['policy_sha256']==hashlib.sha256(files['.']['POLICY.json']).hexdigest()
        assert group['rows']==index['completed']
    if index['stage']=='S5':
        assert len(plan)==176
        assert sum(1 for c in plan if '-wbt' in c['id'])==32
    if index['stage'] in ('S5','S6A','S6B','S6C'):
        frozen=json.loads(files['.']['POLICY.json'])
        assert len(set(c['id'] for c in plan))==len(plan)
        assert {c['env']['SEED'] for c in plan}==set(HELD)
        for c in plan:
            e=c['env']
            assert c['id'].startswith(index['stage']+'-'+str(e['SEED'])+'-')
            assert c['high']==e['ROWS']*768 and e['WAL2']==int(c['engine']=='wal2')
            if index['stage']=='S5':
                assert (e['PROCESSES'],e['PINS'],e['HOLD'],e['ACTIVE'],e['RATE'],e['THRESHOLD'],e['ROWS'])==(0,1,10,0,250,64,1048576)
                assert e['Q']==(0 if c['engine']=='STOCK' else 256) and c['media']=='dual'
                if '-wbt' in c['id']:
                    assert e['CADENCE']==12 and c['sync']=='fdatasync' and c['wbt'] in (1200,2000)
                    assert c['id'].endswith(c['engine']+'-wbt'+str(c['wbt']))
                else:
                    assert e['CADENCE'] in (4,12,50) and c['wbt']==2000
                    assert c['id'].endswith(c['engine']+'-'+str(e['CADENCE'])+'-'+c['sync'])
            else:
                assert c['wbt']==2000 and c['sync']=='fdatasync'
                assert e['PINS']=={10:6,60:4,180:2}[e['HOLD']]
                assert e['CADENCE']==(12 if c['id'].endswith('-B12') else 0)
                assert e['THRESHOLD']==(1000 if c['id'].endswith('-STOCK-1000') else 64)
                if c['id'].endswith('-ADAPT'):
                    rate=e['RATE']
                    possible=[int(n) for n,ns in frozen['budget_ns'].items() if ns*rate < frozen['eta']*NS]
                    expected=max([0]+possible) if rate<frozen['switch_tps'] else 0
                    assert e['Q']==expected and c['engine']==frozen['engine']
                elif c['id'].endswith('-fixed'):
                    assert e['Q']==256 and c['engine']==frozen['engine']
                else:assert e['Q']==0 and c['engine']==('wal2' if c['id'].endswith('-wal2') else 'STOCK')
    builds=json.loads(files['.']['builds.json'])
    src=files['source']
    for line in src['source.sha256'].decode().splitlines():
        value,filename=line.split('  ',1)
        assert hashlib.sha256(src[filename]).hexdigest()==value
    for key,receipt in builds.items():
        engine=receipt['lib']
        if approved is not None:assert engine in approved
        assert key==engine['name']+'-'+engine['sync']
        assert receipt['cmd_source']==hashlib.sha256(src['measure.c']).hexdigest()
        assert len(bytes.fromhex(receipt['sha256']))==32
        assert engine['sync']+'@' in engine['undefined'][0]
    if 'predecessor.json' in files['.']:
        old=json.loads(files['.']['predecessor.json'])
        old_file=path.with_name(old['attempt']+'.tar.zst')
        assert old['archive']['sha256']==digest(old_file)
        from durability_replay import members
        prev=members(old_file)
        assert json.loads(prev['terminal.json'])=={k:v for k,v in old.items() if k!='archive'}
        assert old['completed']==index['completed'][:len(old['completed'])]
        assert prev['plan.json']==files['.']['plan.json']
        for cid in old['completed']:
            original={k.split('/',1)[1]:v for k,v in prev.items() if k.startswith(cid+'/')}
            assert original==files[cid]
        assert index['completed'][len(old['completed'])]+'/stdout.log' not in prev
    rows=[]
    for c in plan:
        assert c['engine']+'-'+c['sync'] in builds
        raw=files[c['id']]
        assert json.loads(raw['cell.json'])==c
        row=replay(raw)
        if c['id'].startswith(('S5-','S6')):
            assert json.loads(raw['wbt.json'])==[c['wbt']]*2
            if c['media']!='single':
                m=json.loads(raw['placement.json'])
                assert m['device']!=m['main']
                if c['media']=='dax':
                    a=json.loads(raw['persistence.json'])
                    assert a['lines']>=a['fences']>0
            if c['id'].startswith('S5-'):
                row.update({'write_'+k:v for k,v in attribution(raw).items()})
        rows.append(row)
        (out/'rows'/(row['id']+'.json')).write_text(json.dumps(row,indent=2)+'\n')
    stage=index['stage']
    gate={}
    if stage=='S1':
        assert len(rows)==30
        gate=m1(rows)
    if stage=='S2':
        assert len(rows)==60
        gate=m2(rows)
        (out/'PREDICTION.json').write_text(json.dumps(dict(model='s + c(Q) < 1 / rate',metric='mean_ns_across_3_seed_means, advancing large steps',selected=gate['selected'],training=index['archive'],costs=gate['prediction']),indent=2)+'\n')
    if stage=='S3':
        assert len(rows)==135
        gate=m3(rows,json.loads(files['.']['PREDICTION.json']))
    if stage.endswith('qual'):
        assert all(r['env']['SEED']==101 for r in rows)
    elif stage.startswith(('S5','S6')):
        gate=submission(rows,stage)
        assert not gate['incomplete']
    if stage=='S3A':
        assert len(rows)==12
        policy=json.loads(files['.']['POLICY.json'])
        for seed in GATE:
            cases=sorted((r['env']['RATE'],r['env']['Q']) for r in rows if r['env']['SEED']==seed)
            assert len(cases)==4 and cases[1][0]<policy['switch_tps']<cases[2][0]
            assert cases[2][1]==cases[3][1]==0
        gate=dict(policy=policy,actions=cases)
    audit=dict(stage=stage,verified=len(rows),mismatches=0,gate=gate,archive=index['archive'],
               sha256=digest(Path(__file__)),readback=terminal['environment']['status'])
    (out/(stage+'_AUDIT.json')).write_text(json.dumps(audit,indent=2)+'\n')
    print(stage,len(rows),gate)

if __name__=='__main__':
    if sys.argv[1]=='--all':
        import final_replay
        final_replay.gather(Path(sys.argv[2]),Path(sys.argv[3]),*sys.argv[4:7],sys.argv[7:])
    else:main(*map(Path,sys.argv[1:]))
