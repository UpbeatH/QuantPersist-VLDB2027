#!/usr/bin/env python3
"""Where do the 5,000 power cuts of one S4 arm land?

usage: M=<repo>/src
       PYTHONPATH=$M/v102_harness:$M/sqlite_wal_quantum \
       python3 cut_accounting.py <ALG1-FIX-fixture.so> FULL|NORMAL <empty work dir>

The fixture is what durability.link() builds.  The workload, the seeds and the
sector draw are those of durability.py (NVMe log, arm ALG1-FIX, Q=256).
"""
import os,random,shutil,struct,sys,ctypes as C
from collections import Counter
from pathlib import Path
import regression as rg

so,mode,work=Path(sys.argv[1]).absolute(),sys.argv[2],Path(sys.argv[3]).absolute()
work.mkdir(parents=True); os.chdir(work)
l=rg.lib=C.CDLL(str(so))
l.sqlite3_errmsg.restype=l.sqlite3_libversion.restype=l.sqlite3_column_text.restype=C.c_char_p
l.qp_events_finish.restype=C.c_uint64
db=Path('db').absolute(); l.qp_vfs(os.fsencode(db),None,0)
d=rg.DB(db,'wal')
d.sql('create table kv(k integer primary key,v integer not null,b blob);'
      'with recursive x(i) as (values(1) union all select i+1 from x where i<48) '
      'insert into kv select i,0,zeroblob(3000) from x;'
      'create table aux(k integer primary key,v integer,b blob);insert into aux select * from kv where k<=24;')
d.rows('pragma wal_checkpoint(truncate)'); shutil.copyfile('db','base')
d.sql('pragma synchronous='+mode); l.qp_events(b'events',0)
for i in range(1,49):
    d.sql(f'begin immediate;update kv set v={i},b=cast(printf("%03000d",{i}) as blob) where k={i};'
          f'update aux set v={i};commit'); l.qp_ack(i)
    if i%12==0:
        for _ in range(16):
            m=rg.Measure(); assert l.qp_step(d.db,256,C.byref(m))==0
            if m.log==m.done: break
l.qp_events_finish(); d.close()
ev=[]
with open('events','rb') as f:
    while h:=f.read(40):
        kind,dev,off,n,_=struct.unpack('<5Q',h)
        if kind==1: f.read(n)
        ev.append((kind,dev,off,n if kind==1 else 0))
seed={'FULL':101,'NORMAL':103}[mode]; count=Counter()
for i in range(5000):
    r=random.Random((seed<<32)+i); cut=r.randint(1,len(ev)); dirty=[set(),set()]
    for kind,dev,off,n in ev[:cut]:
        if kind==1: dirty[dev].update(range(off//512,(off+n-1)//512+1))
        elif kind==2: dirty[dev].clear()
    for dev,name in ((0,'B-tree partly written'),(1,'log partly written')):
        kept=sum(1 for _ in sorted(dirty[dev]) if r.getrandbits(1))
        count[name]+=int(0<kept<len(dirty[dev]))
print(mode,'database bytes',os.path.getsize('base'),dict(count),'sum',sum(count.values()))
# expected: FULL 307200, 421 + 4263 = 4684;  NORMAL 444 + 4509 = 4953
