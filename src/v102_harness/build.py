"""Generate checkpoint variants on the pinned unmodified amalgamation."""
from pathlib import Path
import concurrent.futures, subprocess as sp, sys, json, hashlib, shutil
from build_quantum_source import transform_amalgamation, replace_once, PINNED_SQLITE_C_SHA256
from environment import W

HERE=Path(__file__).resolve().parent
NAMES=('STOCK','BOUND','BOUND+SYNC','STEP','STEP-A','ALG1','ALG1-FIX','wal2')
FLAGS=['gcc','-std=gnu11','-D_GNU_SOURCE','-O2','-g','-pthread','-DSQLITE_ENABLE_WAL=1',
       '-DSQLITE_THREADSAFE=1','-DSQLITE_DEFAULT_MEMSTATUS=0','-DSQLITE_LIKE_DOESNT_MATCH_BLOBS=1']
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
once=replace_once
PRE=r'''
#include <time.h>
#include <fcntl.h>
#include "qp.h"
static _Thread_local Measure met;
static _Thread_local u32 clamp,ceiling;
static uint64_t qp_clock(void){
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC,&t);
  return (uint64_t)t.tv_sec*1000000000+t.tv_nsec;
}
void qp_reset(void){ met=(Measure){.start=qp_clock(),.log=-1,.done=-1}; }
void qp_last(Measure *out){ *out=met; }
static int qp_sync(sqlite3_file *f,int flags){
  uint64_t t=qp_clock();
  int rc=sqlite3OsSync(f,flags);
  met.sync+=qp_clock()-t;
  if(flags && rc==SQLITE_OK)met.syncs++;
  return rc;
}
'''
API=r'''
int qp_step(sqlite3 *db,int q,Measure *out){
  qp_reset();
  met.limit=q;
  int rc;
  QP_CALL
  met.end=qp_clock();
  met.rc=rc;
  *out=met;
  return rc;
}
'''
def variant(name):
    orig=W/('wal2' if name=='wal2' else 'upstream')/'sqlite3.c'
    algo=name.startswith('ALG1')
    if name!='wal2' and sha(orig)!=PINNED_SQLITE_C_SHA256:
        raise ValueError('amalgamation')
    raw=orig.read_bytes()
    t=(transform_amalgamation(raw) if algo else raw).decode()
    if name=='ALG1':
        t='#define OSKT_UNFIXED_ATTEMPTED_GUARD 1\n'+t
    i=t.index('static int walIteratorInit(')
    t=t[:i]+PRE+t[i:]
    if name in ('STEP','STEP-A'):
        t=once(t,'  iLast = pWal->hdr.mxFrame;\n','  iLast = pWal->hdr.mxFrame;\n  if(clamp && iLast>ceiling)iLast=ceiling;\n')
    if algo:
        t=once(t,'  st->entered++;','  uint64_t scan0=qp_clock(),rw0;\n  st->entered++;')
        t=once(t,'  st->durable_frame=osktQuantumDurableFrontier(pWal);',
               '  met.scan+=qp_clock()-scan0;\n  st->durable_frame=osktQuantumDurableFrontier(pWal);')
        t=once(t,'  fileControlStarted=1;','  fileControlStarted=1;rw0=qp_clock();')
        t=once(t,'  st->pages_written++;','  st->pages_written++;met.pages++;')
        t=once(t,'  rc=sqlite3OsSync(pWal->pDbFd,CKPT_SYNC_FLAGS(sync_flags));',
               '  met.rw+=qp_clock()-rw0;\n  rc=qp_sync(pWal->pDbFd,CKPT_SYNC_FLAGS(sync_flags));')
    i=t.index('static int walCheckpoint(')
    j=t.index('\n}\n',i)
    part=t[i:j]
    if name in NAMES[1:5]:
        part=once(part,'    /* Allocate the iterator */','''    if(clamp && eMode==SQLITE_CHECKPOINT_PASSIVE &&
       (u64)mxSafeFrame>(u64)pInfo->nBackfill+clamp)
      mxSafeFrame=pInfo->nBackfill+clamp;
    ceiling=mxSafeFrame;
    /* Allocate the iterator */''')
        part=once(part,'pInfo->nBackfillAttempted = mxSafeFrame;',
                  'if(pInfo->nBackfillAttempted<mxSafeFrame)pInfo->nBackfillAttempted = mxSafeFrame;')
        if name!='BOUND':
            partial='rc=qp_sync(pWal->pDbFd,CKPT_SYNC_FLAGS(sync_flags));'
            if name=='STEP-A':
                partial='''int fd=((unixFile*)pWal->pDbFd)->h;
              uint64_t t0=qp_clock();
              if(sync_file_range(fd,0,0,SYNC_FILE_RANGE_WRITE))rc=SQLITE_IOERR_WRITE;
              else met.asyncs++;
              met.sync+=qp_clock()-t0;'''
            part=once(part,'          if( rc==SQLITE_OK ){\n            AtomicStore(&pInfo->nBackfill, mxSafeFrame);',
                    '          else if(clamp){'+partial+'}\n          if( rc==SQLITE_OK ){\n            AtomicStore(&pInfo->nBackfill, mxSafeFrame);')
    part=once(part,'  pInfo = walCkptInfo(pWal);','  pInfo = walCkptInfo(pWal);\n  met.before=pInfo->nBackfill;')
    part=once(part,'rc = walIteratorInit(', 'uint64_t scan0=qp_clock();\n      rc = walIteratorInit(')
    part=once(part,'assert( rc==SQLITE_OK || pIter==0 );','met.scan+=qp_clock()-scan0;\n      assert( rc==SQLITE_OK || pIter==0 );')
    part=once(part,'while( rc==SQLITE_OK && 0==walIteratorNext','uint64_t rw0=qp_clock();\n        while( rc==SQLITE_OK && 0==walIteratorNext')
    part=once(part,'rc = sqlite3OsWrite(pWal->pDbFd, zBuf, szPage, iOffset);','rc = sqlite3OsWrite(pWal->pDbFd, zBuf, szPage, iOffset);\n          if(!rc)met.pages++;')
    part=once(part,'sqlite3OsFileControl(pWal->pDbFd, SQLITE_FCNTL_CKPT_DONE, 0);','met.rw+=qp_clock()-rw0;\n        sqlite3OsFileControl(pWal->pDbFd, SQLITE_FCNTL_CKPT_DONE, 0);')
    part=once(part,'sqlite3OsSync(pWal->pDbFd, CKPT_SYNC_FLAGS(sync_flags))','qp_sync(pWal->pDbFd, CKPT_SYNC_FLAGS(sync_flags))')
    t=t[:i]+part+t[j:]
    # Bound the measured lock interval by acquisition success and release.
    i=t.index('SQLITE_PRIVATE int sqlite3WalCheckpoint(',t.index('static int walCheckpoint('))
    j=t.index('\n}\n',i)
    part=t[i:j]
    part=once(part,'sqlite3WalDb(pWal, db);','uint64_t locked_at=0; sqlite3WalDb(pWal, db);')
    part=once(part,'pWal->ckptLock = 1;', 'pWal->ckptLock = 1;\n  locked_at=qp_clock();')
    part=once(part,'walUnlockExclusive(pWal, WAL_CKPT_LOCK, 1);','met.lock_ns=qp_clock()-locked_at;\n    walUnlockExclusive(pWal, WAL_CKPT_LOCK, 1);')
    t=t[:i]+part+t[j:]
    call='''clamp=q;
  rc=sqlite3_wal_checkpoint_v2(db,"main",SQLITE_CHECKPOINT_PASSIVE,&met.log,&met.done);
  clamp=0;'''
    if algo:
        t=once(t,'stats->rc=rc;\n  return rc;\n}\n/* OSKT_QUANTUM_API_END */',
               'met.log=nLog;met.done=nCkpt;\n  stats->rc=rc;\n  return rc;\n}\n/* OSKT_QUANTUM_API_END */')
        call='''sqlite3_oskt_quantum_stats st;
  if(q){
    rc=sqlite3_wal_checkpoint_quantum(db,"main",q,&st);
    met.oversized=st.oversized_txn;met.attempted=st.attempted_after;
  }else{'''+call+'}'
    return (t+API.replace('QP_CALL',call)).encode()

def build(root, name, sync):
    folder=root/(name+'-'+sync)
    folder.mkdir()
    up=W/('wal2' if name=='wal2' else 'upstream')
    shutil.copyfile(up/'sqlite3.h',folder/'sqlite3.h')
    shutil.copyfile(HERE/'qp.h',folder/'qp.h')
    c=folder/'engine.c'
    c.write_bytes(variant(name))
    so=folder/'libqp.so'
    flags=FLAGS+(['-DHAVE_FDATASYNC=1'] if sync=='fdatasync' else [])
    cmd=flags+['-fPIC','-shared','-Wl,-Bsymbolic','-I'+str(HERE),str(c),'-ldl','-lm','-o',str(so)]
    with (folder/'gcc.log').open('w') as log:
        sp.run(cmd,check=True,stdout=log,stderr=sp.STDOUT)
    syms=sp.check_output(['nm','-u',so],text=True)
    calls=[line.strip() for line in syms.splitlines() if 'fsync' in line or 'fdatasync' in line]
    if not any(' '+sync+'@' in s for s in calls): raise RuntimeError(calls)
    r=dict(name=name,sync=sync,cmd=cmd,undefined=calls,source=sha(up/'sqlite3.c'),
           header=sha(up/'sqlite3.h'),engine=sha(c),binary=sha(so))
    if name=='wal2':
        r['git']=sp.check_output(['git','-C',up,'rev-parse','HEAD'],text=True).strip()
        if r['git']!='4674bbc6f9b047e79f97d42594f25b7ba262c4d2': raise ValueError(r['git'])
    (folder/'receipt.json').write_text(json.dumps(r,indent=2))
    return r

if __name__=='__main__':
    root=W/sys.argv[1]
    root.mkdir()
    jobs=[(root,n,'fdatasync') for n in NAMES]+[(root,n,'fsync') for n in ('STOCK','BOUND','STEP','STEP-A','ALG1-FIX')]
    for n in NAMES: print(n,len(variant(n)),flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        results=list(pool.map(lambda x:build(*x),jobs))
    (root/'build.json').write_text(json.dumps(results,indent=2))
