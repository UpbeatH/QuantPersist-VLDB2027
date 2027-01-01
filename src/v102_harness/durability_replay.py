"""Recompute correctness counts, independent of the experimental runner."""
import hashlib,tarfile,subprocess as sp,json,sys,random,struct
from pathlib import PurePosixPath,Path
def sha(data):return hashlib.sha256(data).hexdigest()
def members(file):
    with sp.Popen(['zstd','-dc',file],stdout=sp.PIPE) as p:
        data={}
        with tarfile.open(fileobj=p.stdout,mode='r|') as ar:
            for m in ar:
                if m.isdir():continue
                f=PurePosixPath(m.name)
                assert m.isfile() and '..' not in f.parts and not f.is_absolute() and str(f) not in data
                data[str(f)]=ar.extractfile(m).read()
        p.stdout.read()
        assert not p.wait()
    return data
def audit_block(files,terminal):
    size=1 if terminal['qualification'] else 60
    ids=set(terminal['completed'])
    assert len(ids)==len(terminal['completed'])==4*size
    groups={}
    for devices in [1,2]:
        for arm in ['STEP','ALG1-FIX']:
            group=dict(total=0,acks=0,validated=0,mid_drain=0,all_witnesses=0)
            for j in range(size):
                label=f'{arm}-{devices}-{j:03}'
                assert label in ids
                r=json.loads(files[label+'.json'])
                assert r['name']==label and r['index']==j and r['engine']==arm and r['ok']
                assert r['seed']==101+1000*devices+j
                assert r['termination']==-9 and len(r['ack'])==80 and all(a<b for a,b in zip(r['ack'],r['ack'][1:]))
                assert r['ack'][-1]<r['released']<r['ready']
                assert len(r['devices'])==len(r['restore'])==len(r['drop'])==devices
                assert len(set(v['source'] for v in r['devices']))==devices
                assert r['marker']==[True]*devices
                group['all_witnesses']+=1
                for k in ('drop','restore'):
                    assert max(v['suspended'] for v in r[k])<min(v['resumed'] for v in r[k])
                for i,d in enumerate(r['devices']):
                    raw=d['source']
                    n=d['mb']*2048
                    assert r['drop'][i]['table']==f'0 {n} flakey {raw} 0 0 3600 1 drop_writes'
                    assert r['restore'][i]['table']==f'0 {n} linear {raw} 0'
                    assert r['ready']<r['drop'][i]['suspended']<r['drop'][i]['resumed']<r['resumed_at']<r['end']<r['restore'][i]['suspended']
                    assert len(bytes.fromhex(r['image_sha256'][i]))==32
                group['mid_drain']+=int(r['kind']==1 and 0<r['at']<800)
                v=r['recovered']
                assert v['bytes']>=1<<30 and v['integrity']=='ok' and v['ledger']=='262144|0' and v['wal_size']>0
                assert v['keys']==sorted(random.Random(r['seed']).sample(range(262144),800))
                assert all(len(bytes.fromhex(v[x]))==32 for x in ['main','wal'])
                group['acks']+=len(r['ack'])
                group['validated']+=len(v['keys'])
                group['total']+=1
            if size>1:assert 2*group['mid_drain']>=size
            groups[f'{arm}-{devices}']=group
    return groups
def rebuild(data,base):
    pos=0; acks=0;events=[]
    while pos<len(data):
        kind,device,start,length,t=struct.unpack_from('<5Q',data,pos)
        pos+=40
        if kind==4:
            acks+=1
            assert start==acks
        b=data[pos:pos+length] if kind==1 else b''
        if kind==1:pos+=length
        events.append((kind,device,start,b,t,acks))
    assert pos==len(data) and acks==48
    return events
def replay_image(events,base,trial):
    rng=random.Random((trial['seed']<<32)+trial['i'])
    assert trial['cut']==rng.randrange(len(events))+1
    assert events[trial['cut']-1][-1]==trial['ack']
    torn=False
    for dev in (0,1):
        durable=bytearray(base if not dev else b'')
        pending=bytearray(durable)
        sectors=set()
        for op,device,pos,b,_,_ in events[:trial['cut']]:
            if dev!=device:continue
            if op==1:
                if pos>len(pending):pending.extend(bytes(pos-len(pending)))
                pending[pos:pos+len(b)]=b
                sectors.update(range(pos//512,(pos+len(b)+511)//512))
            if op==2:
                durable=pending.copy();sectors.clear()
            if op==3:
                del pending[pos:]
                if len(pending)<pos:pending.extend(bytes(pos-len(pending)))
        chosen=[s for s in sorted(sectors) if rng.getrandbits(1) and s*512<len(pending)]
        assert sha(json.dumps(chosen).encode())==trial['picked'][dev]['sha']
        torn|=0<len(chosen)<len(sectors)
        for s in chosen:
            offset=s*512
            if offset>len(durable):durable.extend(bytes(offset-len(durable)))
            durable[offset:offset+512]=pending[offset:offset+512]
        if len(pending)!=len(durable) and rng.getrandbits(1):
            del durable[len(pending):]
            if len(pending)>len(durable):durable.extend(bytes(len(pending)-len(durable)))
        assert sha(durable)==trial['hashes'][dev]
    return torn
def audit_model(files,terminal):
    plan=json.loads(files['plan.json'])
    live={};verified={}
    for label,arm,q in plan:
        for medium in (0,1):
            key=f'{label}-live-{medium}'
            v=json.loads(files[key+'.json'])
            assert len(v['transactions'])==7 and v['integrity']=='ok'
            assert all(len(t)==64 and t==sorted(t) and t[31]<v['cut_ns']<t[32] for t in v['transactions'])
            assert v['steps'][-1]['log']==v['steps'][-1]['done']>0
            assert all(item['rc']==0 and item['limit']==q for item in v['steps'])
            if medium:assert v['lines']>=v['fences']>0
            live[key]=dict(writers=len(v['transactions']),remaining=v['steps'][-1]['log']-v['steps'][-1]['done'])
        for medium,(mode,negative) in ((m,pair) for m in ('nvme','dax') for pair in [('FULL',0),('NORMAL',0),('FULL',1)]):
            key=f'{label}-{medium}-{mode}-{negative}'
            receipt=json.loads(files[key+'/receipt.json'])
            stream=files[key+'/events'];base=files[key+'/base']
            assert receipt['events_sha']==sha(stream) and receipt['base_sha']==sha(base)
            assert receipt['mode']==mode and receipt['omit_final_db_sync']==negative
            events=rebuild(stream,base)
            assert receipt['steps'][-1]['log']==300 and receipt['steps'][-1]['before']<=275
            assert receipt['pmem']==(medium=='dax') and receipt['quantum']==q
            assert sum(e[0]==5 for e in events)==4*negative
            if negative:
                assert all(events[k-1][:2]==(3,0) for k,e in enumerate(events) if e[0]==5)
                if q:assert any(e[:2]==(2,0) for e in events)
            assert any(e[0]==6 for e in events)==(medium=='dax')
            if medium=='dax':
                assert receipt['lines']>=receipt['fences']>0
                assert all(events[k+1][:2]==(2,1) for k,v in enumerate(events) if v[0]==6)
            ids=set();invalid=0;lost=0;tears=0
            for name,b in files.items():
                if not name.startswith(key+'/sites-'):continue
                for line in b.splitlines():
                    v=json.loads(line)
                    assert v['i'] not in ids
                    ids.add(v['i'])
                    tears+=replay_image(events,base,v)
                    valid=False
                    lines=v['output'].splitlines()
                    if v['rc']==0 and len(lines)==2 and lines[0]=='ok':
                        peak,n,bad,rows,aux=map(int,lines[1].split('|'))
                        valid=peak==n and 0<=n<=min(48,v['ack']+1) and bad==0 and rows==48 and aux==24
                        if valid:
                            lost+=max(0,v['ack']-n)
                            valid=(mode=='NORMAL' or n>=v['ack'])
                    assert valid==v['passed']
                    invalid+=int(not valid)
            required=100 if terminal['mode']=='qualify' else 1000 if negative else 5000
            assert ids==set(range(required)) and tears>0
            assert invalid>=required//10 if negative else invalid==0
            verified[key]=dict(sites=required,partial=tears,invalid=invalid,lost_on_readable_prefix=lost,
                               wal_persistence_events=sum(v[0]==6 for v in events))
    return dict(liveness=live,model=verified)
def replay(path,out):
    assert not sys.flags.optimize
    index=json.loads(path.with_name(path.name.split('.')[0]+'.json').read_bytes())
    with path.open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==index['archive']['sha256']
    files=members(path)
    terminal=json.loads(files['terminal.json'])
    assert all(terminal[k]==index[k] for k in terminal)
    assert terminal['status']=='COMPLETE' and terminal['environment']['status']=='PASS_READBACK'
    items=audit_block(files,terminal) if terminal['stage']=='S4-block' else audit_model(files,terminal)
    report=dict(stage=terminal['stage'],archive=index['archive'],results=items,sha256=sha(Path(__file__).read_bytes()),mismatches=0)
    with out.open('x') as f:json.dump(report,f,indent=2);f.write('\n')
    print(report)
if __name__=='__main__':replay(*map(Path,sys.argv[1:]))
