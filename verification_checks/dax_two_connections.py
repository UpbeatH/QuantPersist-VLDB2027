#!/usr/bin/env python3
"""DAX log + synchronous=NORMAL: is the log durable before a checkpoint overwrites the B-tree?

usage: PYTHONPATH=<v102_qp>:<rp3_quantpersist/sqlite_wal_quantum> python3 dax_two_connections.py <v102_qp> <build02/ALG1-FIX-fdatasync> <empty work dir>

No PMem needed.  The project's pmem_wal_mapping.c is compiled with three edits: the work directory
replaces the DAX mount, the DAX probe is skipped, and every CLWB (or fdatasync) copies the bytes it
would persist into a shadow image.  The shadow image is what survives a power cut.
One connection commits 30 transactions; then the writer itself, or a second connection, runs
ALG1-FIX; the cut is placed after each B-tree page write.  Stock SQLite recovers the result.
The second connection's first sync issues one fdatasync (metadata_pending), so its first
checkpoint is safe; the test reports its first and second checkpoint separately.
"""
import ctypes as C,os,random,shutil,sqlite3,struct,subprocess as sp,sys
from pathlib import Path
import regression as rg

src,engine,work=(Path(x).absolute() for x in sys.argv[1:4]); work.mkdir(parents=True)
t=(src.parent/'rp3_quantpersist/pmem_wal_mapping.c').read_text()
def edit(a,b):
    global t; assert t.count(a)==1,a; t=t.replace(a,b)
edit('"/mnt/pmem1_dax/oskt_4rp/"',f'"{work}/"')
edit('if(!capable()){errno=ENOTSUP;return -1;}','(void)capable;')
edit('if(!(sx.stx_attributes_mask&STATX_ATTR_DAX) || !(sx.stx_attributes&STATX_ATTR_DAX)){errno=ENOTSUP;goto fail;}','')
edit('flush_line(wal->mapping+offset);','memcpy(shadow+offset,wal->mapping+offset,64);(void)flush_line;')
edit('if(fdatasync(wal->fd)!=0)return -1;','if(fdatasync(wal->fd)!=0)return -1;\n    memcpy(shadow,wal->mapping,wal->length);full_syncs++;')
i=t.index('static int remap('); t=t[:i]+'''static char shadow[256UL<<20];static uint64_t full_syncs;
uint64_t emu_full_syncs(void){return full_syncs;}
void emu_media(const char *p,size_t n){FILE *f=fopen(p,"wb");if(!f||fwrite(shadow,1,n,f)!=n||fclose(f))abort();}
'''+t[i:]
if '#include <stdio.h>' not in t: t='#include <stdio.h>\n'+t
if '#include <stdlib.h>' not in t: t='#include <stdlib.h>\n'+t
(work/'emu.c').write_text('#define _GNU_SOURCE\n'+t.replace('#define _GNU_SOURCE\n',''))
sp.run(['gcc','-O2','-std=gnu11','-mclwb','-fPIC','-shared','-I',str(engine),'-I',str(src.parent/'rp3_quantpersist'),
        str(src/'persistence.c'),str(work/'emu.c'),'-L',str(engine),f'-Wl,-rpath,{engine}','-lqp','-o',str(work/'emu.so')],check=True)

def child(mode,two):
    l=rg.lib=C.CDLL(str(work/'emu.so'))
    l.sqlite3_errmsg.restype=l.sqlite3_libversion.restype=l.sqlite3_column_text.restype=C.c_char_p
    for f in ('qp_events_finish','qp_lines','qp_fences','emu_full_syncs'): getattr(l,f).restype=C.c_uint64
    db,log=work/'y.db',work/'y.wal'
    for f in work.glob('y.*'): f.unlink()
    c=sqlite3.connect(db); c.execute('pragma page_size=4096')
    c.executescript('create table t(k integer primary key,b blob);create index i on t(b);')
    r=random.Random(5); c.executemany('insert into t values(?,?)',[(i*10,r.randbytes(700)) for i in range(400)]); c.commit(); c.close()
    l.qp_vfs(os.fsencode(db),os.fsencode(log),1); l.qp_allocate(os.fsencode(log),0)
    w=rg.DB(db,'wal'); w.sql('pragma synchronous='+mode)
    k=rg.DB(db,'wal') if two else w
    if two: k.sql('pragma synchronous='+mode); k.rows('select count(*) from t')
    for turn in (1,2):
        shutil.copyfile(db,work/'y.base')
        for i in range(1,31):
            w.sql('begin;'+''.join(f'insert into t values({(turn*2000+i)*60+j},randomblob(700));' for j in range(1,5))+'commit')
        ev=work/f'y.ev{turn}'; l.qp_events(str(ev).encode(),0)
        lines,full=l.qp_lines(),l.emu_full_syncs()
        while True:                                  # drain the whole backlog, 256 frames a step
            m=rg.Measure(); assert l.qp_step(k.db,256,C.byref(m))==0
            if m.log==m.done: break
        l.qp_events_finish(); lines,full=l.qp_lines()-lines,l.emu_full_syncs()-full
        l.emu_media(str(work/'y.log').encode(),C.c_size_t(8<<20)); media=(work/'y.log').read_bytes()
        pages=[]
        with ev.open('rb') as f:
            while h:=f.read(40):
                kind,dev,off,n,_=struct.unpack('<5Q',h); b=f.read(n) if kind==1 else b''
                if kind==1 and dev==0: pages.append((off,b))
        bad=0; img=bytearray((work/'y.base').read_bytes())
        for off,b in pages[:-1]:
            if off+len(b)>len(img): img.extend(bytes(off+len(b)-len(img)))
            img[off:off+len(b)]=b
            p=work/'y.probe'; p.write_bytes(img); Path(f'{p}-shm').unlink(missing_ok=True); Path(f'{p}-wal').write_bytes(media)
            try:
                c=sqlite3.connect(p); ok=c.execute('pragma integrity_check(1)').fetchone()[0]=='ok'; c.close()
            except sqlite3.DatabaseError: ok=False
            bad+=not ok
        print(f'{mode:6} checkpoint {turn} by {"another connection" if two else "the writer":18}: '
              f'log lines flushed {lines}, fdatasync {full}; corrupt after recovery {bad}/{len(pages)-1}',flush=True)

for mode in ('FULL','NORMAL'):
    for two in (0,1):
        pid=os.fork()
        if not pid:
            try: child(mode,two); os._exit(0)
            except BaseException as e: print('failed',repr(e),flush=True); os._exit(1)
        assert os.waitpid(pid,0)[1]==0
