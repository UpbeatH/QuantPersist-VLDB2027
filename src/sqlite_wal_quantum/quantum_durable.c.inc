/* Process-local evidence of successful FULL writer synchronization.
 * No checkpoint-connection pragma, NORMAL commit, recovered file or caller
 * assertion can populate this cache. Unknown/evicted/generation-changed entries
 * always fall back to the WAL's native xSync. Only the original commit frame,
 * not trailing sector-padding frames, is certified by walFrames().
 */
#define OSKT_DURABLE_SLOTS 64
#define OSKT_DURABLE_NAME 1024
typedef struct OsktQuantumDurable {
  char name[OSKT_DURABLE_NAME];
  u32 salt[2],frame;
  sqlite3_int64 process;
} OsktQuantumDurable;
static OsktQuantumDurable osktQuantumDurableSlots[OSKT_DURABLE_SLOTS];
static unsigned osktQuantumDurableHand;
static void osktQuantumRememberDurable(Wal *wal,u32 frame){
  unsigned i,slot=OSKT_DURABLE_SLOTS;
  size_t n;
  sqlite3_mutex *mutex;
  OsktQuantumDurable *entry;
  if( !wal->zWalName || !frame ) return;
  n=strlen(wal->zWalName);if( n>=OSKT_DURABLE_NAME ) return;
  mutex=sqlite3_mutex_alloc(SQLITE_MUTEX_STATIC_APP1);sqlite3_mutex_enter(mutex);
  for(i=0;i<OSKT_DURABLE_SLOTS;i++){
    if( strcmp(osktQuantumDurableSlots[i].name,wal->zWalName)==0 ){
      slot=i;break;
    }
  }
  if( slot==OSKT_DURABLE_SLOTS ) slot=osktQuantumDurableHand++%OSKT_DURABLE_SLOTS;
  entry=&osktQuantumDurableSlots[slot];
  if( entry->process!=(sqlite3_int64)getpid() || memcmp(entry->salt,wal->hdr.aSalt,8)!=0 || strcmp(entry->name,wal->zWalName)!=0 ){
    memcpy(entry->name,wal->zWalName,n+1);memcpy(entry->salt,wal->hdr.aSalt,8);
    entry->process=(sqlite3_int64)getpid();entry->frame=0;
  }
  if( frame>entry->frame ) entry->frame=frame;
  sqlite3_mutex_leave(mutex);
}
static u32 osktQuantumDurableFrontier(Wal *wal){
  unsigned i;u32 frame=0;sqlite3_mutex *mutex;
  if( !wal->zWalName ) return 0;
  mutex=sqlite3_mutex_alloc(SQLITE_MUTEX_STATIC_APP1);sqlite3_mutex_enter(mutex);
  for(i=0;i<OSKT_DURABLE_SLOTS;i++){
    OsktQuantumDurable *entry=&osktQuantumDurableSlots[i];
    if( entry->process==(sqlite3_int64)getpid() && strcmp(entry->name,wal->zWalName)==0 && memcmp(entry->salt,wal->hdr.aSalt,8)==0 ){
      frame=entry->frame;break;
    }
  }
  sqlite3_mutex_leave(mutex);return frame;
}
