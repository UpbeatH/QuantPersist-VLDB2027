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
    torn=0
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
        torn|=int(0<len(chosen)<len(sectors))<<dev
        for s in chosen:
            offset=s*512
            if offset>len(durable):durable.extend(bytes(offset-len(durable)))
            durable[offset:offset+512]=pending[offset:offset+512]
        if len(pending)!=len(durable) and rng.getrandbits(1):
            del durable[len(pending):]
            if len(pending)>len(durable):durable.extend(bytes(len(pending)-len(durable)))
        assert sha(durable)==trial['hashes'][dev]
    return torn

from collections import Counter
from concurrent.futures import ProcessPoolExecutor
def recount(key):
    rec=json.loads(data[key+'/receipt.json'])
    blob=data[key+'/events']
    base=data[key+'/base']
    assert sha(blob)==rec['events_sha'] and sha(base)==rec['base_sha']
    events=rebuild(blob,base)
    by=Counter(); observed={}; fail=0
    for name in sorted(data):
        if not name.startswith(key+'/sites-'):continue
        for line in data[name].splitlines():
            v=json.loads(line)
            assert v['i'] not in observed
            assert v['seed']==(103 if 'NORMAL' in key else 101)
            mask=replay_image(events,base,v)
            by[['neither','btree_partial_only','log_partial_only','both'][mask]]+=1
            observed[v['i']]=[v['cut'],v['picked'],v['ack']]
            fail+=int(not v['passed'])
    assert set(observed)==set(range(1000 if key.endswith('1') else 5000))
    assert fail>=100 if key.endswith('1') else fail==0
    return key,dict(**{k:by[k] for k in ['btree_partial_only','log_partial_only','both','neither']},
        n=len(observed),fail=fail,draw_digest=sha(json.dumps(observed,sort_keys=True).encode()),
        q=rec['quantum'],engine_fixture=rec['library'],db_bytes=len(base))
def sealed(h,name):
    p=h/(name+'.tar.zst')
    arc=json.loads((h/(name+'.json')).read_bytes())['archive']
    with p.open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==arc['sha256']
    return members(p),arc
if __name__=='__main__':
    import multiprocessing as mp
    assert not sys.flags.optimize
    h,dest=map(Path,sys.argv[1:])
    data,arc=sealed(h,'model1')
    keys=[x['case'] for x in json.loads(data['offline.json'])]
    assert len(set(keys))==len(keys)==30
    with ProcessPoolExecutor(20,mp_context=mp.get_context('fork')) as pool:
        groups=dict(pool.map(recount,keys))
    seen=set(); n=0; full=Counter()
    for k,z in groups.items():
        arm,media,mode,neg=k.rsplit('-',3)
        seen.add((media,mode,neg,z['engine_fixture'],z['q'],z['draw_digest']))
        n+=z['n']
        if arm=='ADAPT-Q256':assert z==groups[k.replace(arm,'ALG1-FIX')]
        if mode=='FULL' and neg=='0':full.update({v:z[v] for v in ('btree_partial_only','log_partial_only','both','neither')})
    distinct=sum(1000 if k[2]=='1' else 5000 for k in seen)
    x=groups['ALG1-FIX-nvme-FULL-0']
    out=dict(archive=arc,total=n,distinct_policy_stratified_draws=distinct,groups=groups,full=full,
        distinct_definition='deduplicate identical policy binary, Q and seeded cut sequences within medium/mode/control, not distinct images',
        classification='nonempty strict subset of dirty sectors survived on that file; dax denotes modeled PMEM WAL')
    dest.write_text(json.dumps(out,indent=2)+'\n')
    print(n,distinct,full,x,flush=True)
    assert (n,distinct,x['btree_partial_only'],x['log_partial_only'],x['both'])==(110000,88000,421,4263,0)
