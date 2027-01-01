"""Filter primary disk write requests and attribute overlap with B-tree and journal extents."""
import contextlib,os,fcntl,struct,re,signal,subprocess as sp,time,selectors,json
from pathlib import Path

PROGRAM=r'''
BEGIN { printf("READY %llu\n",nsecs); }
tracepoint:block:block_rq_issue
/args->dev == (uint32)(259 << 20) && args->nr_sector > 0 &&
 (strncmp(args->rwbs,"W",1)==0 || strncmp(args->rwbs,"FW",2)==0)/
{
  printf("%llu %llu %u %s\n",nsecs,args->sector,args->nr_sector,args->comm);
  @count=count();
}
END { printf("END %llu\n",nsecs); }
'''
def fiemap(db,offset):
    # FS_IOC_FIEMAP returns byte offsets relative to the partition.
    result=[]
    with db.open('rb') as file:
        start=0
        while True:
            buf=bytearray(32+256*56)
            struct.pack_into('=QQIIII',buf,0,start,(1<<64)-1-start,0,0,256,0)
            fcntl.ioctl(file.fileno(),0xc020660b,buf)
            count=struct.unpack_from('=I',buf,20)[0]
            if count==0:break
            for j in range(count):
                logical,physical,size,_,_,flags=struct.unpack_from('=QQQQQI',buf,32+56*j)
                assert not flags&6 and physical%512==size%512==0 and size>0
                result.append((offset+physical//512,offset+(physical+size)//512))
                start=logical+size
            if flags&1:break
    assert result and sum(y-x for x,y in result)*512>=db.stat().st_size
    return sorted(result)
def maps(db,out):
    assert Path('/sys/class/block/nvme0n1/dev').read_text().strip()=='259:0'
    assert db.stat().st_dev==Path('/dev/nvme0n1p2').stat().st_rdev
    offset=int(Path('/sys/class/block/nvme0n1p2/start').read_text())
    for i in range(1,4):
        p=sp.run(['debugfs','-R','stat <8>','/dev/nvme0n1p2'],text=True,capture_output=True)
        raw=p.stdout
        (out/f'journal_query_{i}.json').write_text(json.dumps(dict(rc=p.returncode,stderr=p.stderr,stdout=raw)))
        if p.returncode==0 and re.search(r'\bSize:\s*(\d+)',raw):break
    else:raise RuntimeError('no journal mapping after three read-only queries')
    (out/'journal_stat.txt').write_text(raw)
    size=int(re.search(r'\bSize:\s*(\d+)',raw).group(1))
    fs=os.statvfs(db)
    ext=[]
    for m in re.finditer(r'\((\d+)(?:-(\d+))?\):(\d+)(?:-(\d+))?',raw):
        a,b,p,q=m.groups()
        assert int(b or a)-int(a)==int(q or p)-int(p)
        ext.append((offset+int(p)*fs.f_bsize//512,offset+(1+int(q or p))*fs.f_bsize//512))
    assert size>0 and sum((y-x)*512 for x,y in ext)==size
    record=dict(db=fiemap(db,offset),journal=sorted(ext),offset=offset,block=fs.f_bsize)
    (out/'ranges.json').write_text(json.dumps(record))
    return record
@contextlib.contextmanager
def record(db,out):
    ranges=maps(db,out)
    (out/'trace.bt').write_text(PROGRAM)
    with (out/'trace.err').open('x') as err,(out/'issues.txt').open('xb') as dst:
        with sp.Popen(['taskset','-c','26-35','bpftrace','-B','line',out/'trace.bt'],
                      stdout=sp.PIPE,stderr=err,bufsize=65536,env=dict(os.environ,BPFTRACE_PERF_RB_PAGES='256')) as p:
            # Consume this probe's output only.
            import threading
            initial=threading.Event()
            def consume():
                for line in p.stdout:
                    dst.write(line)
                    if line.startswith(b'READY '):initial.set()
            t=threading.Thread(target=consume)
            t.start()
            try:
                if not initial.wait(25):raise RuntimeError('trace not ready')
                yield
            finally:
                if p.poll() is None:p.send_signal(signal.SIGINT)
                p.wait(timeout=30)
                t.join()
    assert p.returncode==0 and 'lost' not in (out/'trace.err').read_text().lower()
    assert ranges['db']==fiemap(db,ranges['offset'])
    assert b'END ' in (out/'issues.txt').read_bytes()
