/* Mainline QuantPersist bounded quantum checkpoint step (matching Algorithm 1).
 * Monotonic nBackfillAttempted progression is active by default so post-recovery
 * checkpoints drain cleanly; define OSKT_UNFIXED_ATTEMPTED_GUARD=1 (used by build.py
 * for the 'ALG1' negative-control arm) only to reproduce the Figure 6(a) abort wedge.
 */
/* OSKT_QUANTUM_BACKFILL_BEGIN: CKPT and reader-slot-0 exclusive locks held. */
typedef struct OsktQuantumVersion { u32 pgno, frame; } OsktQuantumVersion;
static int osktQuantumVersionCompare(const void *left, const void *right){
  const OsktQuantumVersion *a = (const OsktQuantumVersion *)left;
  const OsktQuantumVersion *b = (const OsktQuantumVersion *)right;
  if( a->pgno < b->pgno ) return -1;
  if( a->pgno > b->pgno ) return 1;
  return a->frame < b->frame ? -1 : a->frame > b->frame;
}
/* Frame headers are strided by a full page. A bounded contiguous read includes
 * intervening page payloads, but never reads beyond the final safe header.
 * The collected page/frame map is reused after the transaction boundary is known.
 */
#define OSKT_Q_BATCH_FRAMES 64
#define OSKT_Q_MAX_FRAMES 1048576
static int osktQuantumBackfill(
  Wal *pWal, sqlite3 *db, volatile WalCkptInfo *pInfo,
  u32 safeFrame, int sync_flags, u8 *zBuf
){
  OsktQuantumContext *ctx = osktQuantumContext;
  sqlite3_oskt_quantum_stats *st = ctx->stats;
  WalIndexHdr *live = (WalIndexHdr *)walIndexHdr(pWal);
  OsktQuantumVersion *versions = 0;
  u32 f = pInfo->nBackfill, target = f, targetPages = 0;
  u32 nVersion = 0, i, capacity = 0, batchFirst = 0, batchCount = 0;
  u64 frame, limit;
  int rc = SQLITE_OK, szPage = walPagesize(pWal), fileControlStarted = 0;
  u8 *batch = 0;
  int stride = szPage + WAL_FRAME_HDRSIZE;
  st->entered++;
  st->f = f; st->s = safeFrame; st->t = f;
  st->attempted_before = pInfo->nBackfillAttempted;
  st->attempted_after = st->attempted_before;
  memcpy(st->salt, pWal->hdr.aSalt, sizeof(st->salt));
  if( ctx->db!=db || !pWal->ckptLock || pWal->writeLock ) return SQLITE_MISUSE;
  if( memcmp(live->aSalt,pWal->hdr.aSalt,8)!=0 ){
    st->outcome = 4; return SQLITE_ABORT;
  }
#ifdef OSKT_UNFIXED_ATTEMPTED_GUARD
  if( pInfo->nBackfillAttempted>f ){
    st->outcome = 3; return SQLITE_ABORT;
  }
#endif
  if( safeFrame<=f ) return SQLITE_OK;
  batch = sqlite3_malloc64((u64)OSKT_Q_BATCH_FRAMES*stride);
  if( !batch ){ rc=SQLITE_NOMEM_BKPT; goto oskt_q_done; }
  limit = (u64)f + ctx->quantum;
  for(frame=(u64)f+1; frame<=safeFrame; frame++){
    u32 databasePages;
    u8 *header;
    /* Only an oversized first transaction justifies scanning past budget. */
    if( frame>limit && target!=f ) break;
    if( frame-(u64)f>OSKT_Q_MAX_FRAMES ){
      rc=SQLITE_TOOBIG; goto oskt_q_done;
    }
    if( !batchCount || frame>=(u64)batchFirst+batchCount ){
      u64 remaining=(u64)safeFrame-frame+1;
      int bytes;
      batchFirst=(u32)frame;
      batchCount=(u32)(remaining<OSKT_Q_BATCH_FRAMES ? remaining : OSKT_Q_BATCH_FRAMES);
      bytes=(int)(batchCount-1)*stride+WAL_FRAME_HDRSIZE;
      rc=sqlite3OsRead(pWal->pWalFd,batch,bytes,walFrameOffset(batchFirst,szPage));
      if( rc!=SQLITE_OK ) goto oskt_q_done;
    }
    header=batch+(frame-batchFirst)*stride;
    if( sqlite3Get4byte(header)==0 || memcmp(header+8,pWal->hdr.aSalt,8)!=0 ){
      rc=SQLITE_CORRUPT_BKPT; goto oskt_q_done;
    }
    if( nVersion==capacity ){
      u32 next=capacity ? capacity*2 : OSKT_Q_BATCH_FRAMES;
      OsktQuantumVersion *grown=sqlite3_realloc64(versions,(u64)next*sizeof(*versions));
      if( !grown ){ rc=SQLITE_NOMEM_BKPT; goto oskt_q_done; }
      versions=grown;capacity=next;
    }
    versions[nVersion].pgno=sqlite3Get4byte(header);
    versions[nVersion++].frame=(u32)frame;
    st->scanned_headers++;
    databasePages = sqlite3Get4byte(header+4);
    if( databasePages ){
      if( frame<=limit ){
        target=(u32)frame; targetPages=databasePages;
      }else{
        if( target==f ){
          target=(u32)frame; targetPages=databasePages;
          st->oversized_txn=1;
        }
        break;
      }
    }
  }
  if( target==f ) goto oskt_q_done;
  st->t=target;
  st->outcome=st->oversized_txn ? 2 : 1;
  /* Reuse the single scan; discard frames after T and pages beyond DB size. */
  for(i=0,st->page_versions=0; i<nVersion; i++){
    if( versions[i].frame<=target && versions[i].pgno<=targetPages ){
      versions[st->page_versions++]=versions[i];
    }
  }
  nVersion=st->page_versions;
  qsort(versions,nVersion,sizeof(*versions),osktQuantumVersionCompare);
  /* Compact duplicate pages to their final version at or below T. */
  for(i=0,st->page_versions=0; i<nVersion; i++){
    if( i+1==nVersion || versions[i+1].pgno!=versions[i].pgno ){
      versions[st->page_versions++]=versions[i];
    }
  }
  st->durable_frame=osktQuantumDurableFrontier(pWal);
  if( target<=st->durable_frame ){
    st->wal_sync_skipped=1;
  }else{
    rc=sqlite3OsSync(pWal->pWalFd,CKPT_SYNC_FLAGS(sync_flags));
    if( rc!=SQLITE_OK ) goto oskt_q_done;
  }
  osktQuantumFaultPoint("after_wal_sync");
  /* Never reduce an attempted frontier from an earlier failed call or walIndexRecover. */
#ifdef OSKT_UNFIXED_ATTEMPTED_GUARD
  if( pInfo->nBackfillAttempted>target ){
    st->outcome=3; rc=SQLITE_ABORT; goto oskt_q_done;
  }
  pInfo->nBackfillAttempted=target;
  st->attempted_after=target;
#else
  if( pInfo->nBackfillAttempted<target ) pInfo->nBackfillAttempted=target;
  st->attempted_after=pInfo->nBackfillAttempted;
#endif
  sqlite3OsFileControl(pWal->pDbFd,SQLITE_FCNTL_CKPT_START,0);
  fileControlStarted=1;
  for(i=0; i<st->page_versions; i++){
    i64 offset;
    if( AtomicLoad(&db->u1.isInterrupted) ){
      rc=db->mallocFailed ? SQLITE_NOMEM_BKPT : SQLITE_INTERRUPT;
      goto oskt_q_done;
    }
    offset=walFrameOffset(versions[i].frame,szPage)+WAL_FRAME_HDRSIZE;
    rc=sqlite3OsRead(pWal->pWalFd,zBuf,szPage,offset);
    if( rc!=SQLITE_OK ) goto oskt_q_done;
    offset=((i64)versions[i].pgno-1)*szPage;
    rc=sqlite3OsWrite(pWal->pDbFd,zBuf,szPage,offset);
    if( rc!=SQLITE_OK ) goto oskt_q_done;
    st->pages_written++;
    if( st->pages_written==1 ) osktQuantumFaultPoint("after_partial_page_write");
  }
  if( memcmp(live->aSalt,pWal->hdr.aSalt,8)!=0 ){
    st->outcome=4; rc=SQLITE_ABORT; goto oskt_q_done;
  }
  if( target==live->mxFrame ){
    rc=sqlite3OsTruncate(pWal->pDbFd,(i64)targetPages*szPage);
    if( rc!=SQLITE_OK ) goto oskt_q_done;
  }
  /* Publish no safe backfill frontier before its main-database pages are durable,
   * including partial quanta. Only a successful FULL writer synchronization
   * can certify a skipped WAL sync; checkpoint-connection FULL is no proof.
   */
  rc=sqlite3OsSync(pWal->pDbFd,CKPT_SYNC_FLAGS(sync_flags));
  if( rc!=SQLITE_OK ) goto oskt_q_done;
  osktQuantumFaultPoint("before_nbackfill_publish");
  AtomicStore(&pInfo->nBackfill,target);
  osktQuantumFaultPoint("after_nbackfill_publish");
oskt_q_done:
  if( fileControlStarted ) sqlite3OsFileControl(pWal->pDbFd,SQLITE_FCNTL_CKPT_DONE,0);
  sqlite3_free(batch);
  sqlite3_free(versions);
  st->attempted_after=pInfo->nBackfillAttempted;
  if( rc!=SQLITE_OK && st->outcome!=3 && st->outcome!=4 ) st->outcome=5;
  st->rc=rc;
  return rc;
}
/* OSKT_QUANTUM_BACKFILL_END */
