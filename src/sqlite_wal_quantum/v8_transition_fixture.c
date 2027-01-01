/* Private patched-SQLite crash fixture. It never kills any other process.
 * Invocation requires an explicit self-fault flag; normal execution is refused.
 * This file is source only until the parent executor compiles/runs it remotely. */
#define _POSIX_C_SOURCE 200809L
#include "quantum_api.h"
#include <errno.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/prctl.h>
#include <unistd.h>

#define PAYLOAD_BYTES 4096
#define LIVE_ROWS 16
#define WORKSPACE "/mnt/nvme1/oskt_4rp_workspace/"
#ifndef OSKT_FAULT_TERMINAL_RECEIPT
#define OSKT_FAULT_TERMINAL_RECEIPT(db) ((void)(db))
#endif
static const char *fault_site;
static int fault_enabled;
static sqlite3_oskt_quantum_stats *active_stats;
static unsigned int active_quantum;

static uint64_t fnv(uint64_t h,const unsigned char *p,int n){
  int i;for(i=0;i<n;i++){h^=p[i];h*=UINT64_C(1099511628211);}return h;
}
static void payload(unsigned char *p,unsigned int seed,int tx,int ordinal){
  uint32_t x=seed ^ ((uint32_t)tx*UINT32_C(2654435761)) ^ ((uint32_t)ordinal*UINT32_C(2246822519));
  int i;for(i=0;i<PAYLOAD_BYTES;i++){x=x*UINT32_C(1664525)+UINT32_C(1013904223);p[i]=(unsigned char)(x>>24);}
}
static void hash_text(char *out,uint64_t value){snprintf(out,17,"%016llx",(unsigned long long)value);}
static int sql(sqlite3 *db,const char *text){
  char *message=0;int rc=sqlite3_exec(db,text,0,0,&message);
  if(rc!=SQLITE_OK)fprintf(stderr,"SQL rc=%d: %s\n",rc,message?message:"unknown");
  sqlite3_free(message);return rc;
}
static int scalar(sqlite3 *db,const char *text,sqlite3_int64 *out){
  sqlite3_stmt *s=0;int rc=sqlite3_prepare_v2(db,text,-1,&s,0);
  if(rc==SQLITE_OK){rc=sqlite3_step(s);if(rc==SQLITE_ROW){*out=sqlite3_column_int64(s,0);rc=SQLITE_OK;}}
  {int r=sqlite3_finalize(s);if(rc==SQLITE_OK)rc=r;}return rc;
}
static int wal_frame_count(sqlite3 *db,sqlite3_int64 *out){
  sqlite3_stmt *stmt=0;int rc=sqlite3_prepare_v2(db,"PRAGMA main.wal_checkpoint(NOOP)",-1,&stmt,0);
  if(!rc){int step=sqlite3_step(stmt);
    if(step==SQLITE_ROW && sqlite3_column_int(stmt,0)==0){*out=sqlite3_column_int64(stmt,1);rc=SQLITE_OK;}
    else rc=step==SQLITE_ROW?SQLITE_BUSY:step;
  }
  {int last=sqlite3_finalize(stmt);if(!rc)rc=last;}return rc;
}
static void fault_callback(const char *site,void *ignored){
  sqlite3 *writer=(sqlite3 *)ignored;
  if(!fault_enabled || strcmp(site,fault_site)!=0)return;
  if(strcmp(site,"after_partial_page_write")==0 &&
     (!active_stats || active_stats->page_versions<2 || active_stats->pages_written!=1)){
    printf("{\"event\":\"fault_site_skipped\",\"reason\":\"not_strictly_partial\"}\n");fflush(stdout);return;
  }
  OSKT_FAULT_TERMINAL_RECEIPT(writer);
  printf("{\"event\":\"fault_reached\",\"fault_point\":\"%s\",\"self_pid\":%ld,"
         "\"quantum\":%u,\"f\":%u,\"s\":%u,\"t\":%u,\"pages_written\":%u,\"page_versions\":%u,\"native_reset\":%s}\n",
         site,(long)getpid(),active_quantum,active_stats?active_stats->f:0,active_stats?active_stats->s:0,
         active_stats?active_stats->t:0,active_stats?active_stats->pages_written:0,
         active_stats?active_stats->page_versions:0,active_stats?"false":"true");
  fflush(stdout);
  if(kill(getpid(),SIGKILL)!=0){fprintf(stderr,"self SIGKILL failed: %d\n",errno);_exit(89);}
  _exit(90);
}
static int allowed_site(const char *site){
  return !strcmp(site,"after_wal_sync") || !strcmp(site,"after_partial_page_write") ||
         !strcmp(site,"before_nbackfill_publish") || !strcmp(site,"after_nbackfill_publish") ||
         !strcmp(site,"generation_reuse");
}
static int write_transaction(sqlite3 *db,int tx,unsigned int seed,int nrows){
  sqlite3_stmt *item=0,*live=0,*meta=0;
  unsigned char bytes[PAYLOAD_BYTES];char text[17],aggregate_text[17];
  uint64_t aggregate=UINT64_C(14695981039346656037);int ordinal,rc;
  rc=sql(db,"BEGIN IMMEDIATE");if(rc!=SQLITE_OK)return rc;
  rc=sqlite3_prepare_v2(db,"INSERT INTO items VALUES(?1,?2,?3,?4)",-1,&item,0);if(rc!=SQLITE_OK)goto done;
  rc=sqlite3_prepare_v2(db,"UPDATE live SET version=version+1,last_tx=?1,checksum=?2,payload=?3 WHERE id=?4",-1,&live,0);if(rc!=SQLITE_OK)goto done;
  for(ordinal=0;ordinal<nrows;ordinal++){
    payload(bytes,seed,tx,ordinal);hash_text(text,fnv(UINT64_C(14695981039346656037),bytes,PAYLOAD_BYTES));
    aggregate=fnv(aggregate,bytes,PAYLOAD_BYTES);
    if((rc=sqlite3_bind_int(item,1,tx))!=SQLITE_OK || (rc=sqlite3_bind_int(item,2,ordinal))!=SQLITE_OK ||
       (rc=sqlite3_bind_text(item,3,text,-1,SQLITE_TRANSIENT))!=SQLITE_OK ||
       (rc=sqlite3_bind_blob(item,4,bytes,PAYLOAD_BYTES,SQLITE_TRANSIENT))!=SQLITE_OK)goto done;
    rc=sqlite3_step(item);if(rc!=SQLITE_DONE)goto done;
    rc=sqlite3_reset(item);if(rc!=SQLITE_OK)goto done;
    if((rc=sqlite3_bind_int(live,1,tx))!=SQLITE_OK || (rc=sqlite3_bind_text(live,2,text,-1,SQLITE_TRANSIENT))!=SQLITE_OK ||
       (rc=sqlite3_bind_blob(live,3,bytes,PAYLOAD_BYTES,SQLITE_TRANSIENT))!=SQLITE_OK ||
       (rc=sqlite3_bind_int(live,4,(tx+ordinal+(int)(seed%LIVE_ROWS))%LIVE_ROWS))!=SQLITE_OK)goto done;
    rc=sqlite3_step(live);if(rc!=SQLITE_DONE)goto done;
    rc=sqlite3_reset(live);if(rc!=SQLITE_OK)goto done;
  }
  hash_text(aggregate_text,aggregate);
  rc=sqlite3_prepare_v2(db,"INSERT INTO transactions VALUES(?1,?2,?3)",-1,&meta,0);if(rc!=SQLITE_OK)goto done;
  if((rc=sqlite3_bind_int(meta,1,tx))!=SQLITE_OK || (rc=sqlite3_bind_int(meta,2,nrows))!=SQLITE_OK ||
     (rc=sqlite3_bind_text(meta,3,aggregate_text,-1,SQLITE_TRANSIENT))!=SQLITE_OK)goto done;
  rc=sqlite3_step(meta);if(rc!=SQLITE_DONE)goto done;
  rc=sqlite3_finalize(meta);meta=0;if(rc!=SQLITE_OK)goto done;
  rc=sqlite3_finalize(item);item=0;if(rc!=SQLITE_OK)goto done;
  rc=sqlite3_finalize(live);live=0;if(rc!=SQLITE_OK)goto done;
  rc=sql(db,"COMMIT");
  if(rc==SQLITE_OK){
    printf("{\"event\":\"ack\",\"txid\":%d,\"rows\":%d,\"checksum\":\"%s\"}\n",tx,nrows,aggregate_text);
    fflush(stdout);
  }
done:
  if(meta)sqlite3_finalize(meta);if(item)sqlite3_finalize(item);if(live)sqlite3_finalize(live);
  if(rc!=SQLITE_OK)sql(db,"ROLLBACK");return rc;
}
int main(int argc,char **argv){
  sqlite3 *writer=0,*reader=0;sqlite3_oskt_quantum_stats stats;
  struct stat st;char wal_path[4096],text[128];
  unsigned int seed,quantum,quantum_after,presteps;int rc=SQLITE_ERROR,tx=0,i,nlog=-1,nckpt=-1;
  sqlite3_int64 snapshot=-1,after=-1,logical_frames=-1;unsigned long long required_frames;
  if(argc!=8 || strcmp(argv[7],"--enable-self-sigkill") || !allowed_site(argv[3]))return 64;
  {pid_t parent=getppid();if(parent<=1 || prctl(PR_SET_PDEATHSIG,SIGKILL) || getppid()!=parent)return 69;}
  if(strncmp(argv[1],WORKSPACE,strlen(WORKSPACE)) || strstr(argv[1],"..") || access(argv[1],F_OK)==0)return 65;
  seed=(unsigned int)strtoul(argv[2],0,10);fault_site=argv[3];
  presteps=(unsigned int)strtoul(argv[4],0,10);quantum=(unsigned int)strtoul(argv[5],0,10);
  quantum_after=(unsigned int)strtoul(argv[6],0,10);
  if(presteps!=1 || quantum<64 || quantum>1024 || quantum_after<64 || quantum_after>1024 || quantum==quantum_after)return 66;
  if(strcmp(sqlite3_libversion(),"3.51.3"))return 67;
  if(snprintf(wal_path,sizeof(wal_path),"%s-wal",argv[1])>=(int)sizeof(wal_path))return 68;
  rc=sqlite3_open_v2(argv[1],&writer,SQLITE_OPEN_READWRITE|SQLITE_OPEN_CREATE|SQLITE_OPEN_FULLMUTEX,0);if(rc!=SQLITE_OK)goto done;
  rc=sql(writer,"PRAGMA page_size=4096; PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;"
                "PRAGMA wal_autocheckpoint=0; PRAGMA cache_size=-8192;"
                "CREATE TABLE metadata(seed INTEGER NOT NULL);"
                "CREATE TABLE transactions(txid INTEGER PRIMARY KEY,nrows INTEGER NOT NULL,checksum TEXT NOT NULL);"
                "CREATE TABLE items(txid INTEGER NOT NULL,ordinal INTEGER NOT NULL,checksum TEXT NOT NULL,payload BLOB NOT NULL,PRIMARY KEY(txid,ordinal));"
                "CREATE TABLE live(id INTEGER PRIMARY KEY,version INTEGER NOT NULL,last_tx INTEGER NOT NULL,checksum TEXT NOT NULL,payload BLOB NOT NULL);"
                "BEGIN IMMEDIATE;");if(rc!=SQLITE_OK)goto done;
  sqlite3_snprintf(sizeof(text),text,"INSERT INTO metadata VALUES(%u)",seed);rc=sql(writer,text);if(rc!=SQLITE_OK)goto done;
  for(i=0;i<LIVE_ROWS;i++){
    sqlite3_snprintf(sizeof(text),text,"INSERT INTO live VALUES(%d,0,0,'0000000000000000',zeroblob(4096))",i);
    rc=sql(writer,text);if(rc!=SQLITE_OK)goto done;
  }
  rc=sql(writer,"COMMIT");if(rc!=SQLITE_OK)goto done;
  rc=sqlite3_wal_checkpoint_v2(writer,"main",SQLITE_CHECKPOINT_TRUNCATE,&nlog,&nckpt);if(rc!=SQLITE_OK)goto done;
  if(stat(wal_path,&st) || st.st_size!=0){rc=SQLITE_ERROR;goto done;}
  printf("{\"event\":\"initialized\",\"init_wal_truncated\":true,\"seed\":%u,\"sqlite_version\":\"%s\",\"source_id\":\"%s\"}\n",seed,sqlite3_libversion(),sqlite3_sourceid());fflush(stdout);
  rc=sqlite3_open_v2(argv[1],&reader,SQLITE_OPEN_READONLY|SQLITE_OPEN_FULLMUTEX,0);if(rc!=SQLITE_OK)goto done;
  rc=sql(reader,"BEGIN");if(rc!=SQLITE_OK)goto done;
  rc=scalar(reader,"SELECT count(*) FROM transactions",&snapshot);if(rc!=SQLITE_OK || snapshot!=0){rc=SQLITE_ERROR;goto done;}
  printf("{\"event\":\"reader_pinned\",\"snapshot_transactions\":%lld}\n",(long long)snapshot);fflush(stdout);
  required_frames=(unsigned long long)(quantum>quantum_after?quantum:quantum_after)*(presteps+3U)+128U;
  for(tx=1;tx<=4096;tx++){
    int nrows=2+(int)((seed+(unsigned int)tx*17U)%7U);
    rc=write_transaction(writer,tx,seed,nrows);if(rc!=SQLITE_OK)goto done;
    if(stat(wal_path,&st)){rc=SQLITE_IOERR;goto done;}
    rc=wal_frame_count(writer,&logical_frames);if(rc!=SQLITE_OK)goto done;
    if(logical_frames>=0 && (unsigned long long)logical_frames>=required_frames)break;
  }
  if(tx>4096){rc=SQLITE_TOOBIG;goto done;}
  printf("{\"event\":\"writer_done\",\"wal_bytes\":%lld,\"transactions\":%d}\n",(long long)st.st_size,tx);fflush(stdout);
  rc=sqlite3_wal_checkpoint_quantum(writer,"main",quantum,&stats);if(rc!=SQLITE_OK)goto done;
  rc=scalar(reader,"SELECT count(*) FROM transactions",&after);if(rc!=SQLITE_OK || after!=snapshot){rc=SQLITE_ERROR;goto done;}
  printf("{\"event\":\"reader_snapshot_verified\",\"before\":%lld,\"after\":%lld}\n",(long long)snapshot,(long long)after);fflush(stdout);
  rc=sql(reader,"ROLLBACK");if(rc!=SQLITE_OK)goto done;
  rc=sqlite3_close(reader);reader=0;if(rc!=SQLITE_OK)goto done;
  printf("{\"event\":\"reader_released\",\"acknowledged_transactions\":%d}\n",tx);fflush(stdout);
  rc=sqlite3_oskt_quantum_fault_hook(fault_callback,writer);if(rc!=SQLITE_OK)goto done;
  for(i=0;i<presteps;i++){
    active_stats=&stats;active_quantum=quantum;rc=sqlite3_wal_checkpoint_quantum(writer,"main",quantum,&stats);
    if(rc!=SQLITE_OK || !stats.entered || stats.t<=stats.f){rc=SQLITE_ERROR;goto done;}
    printf("{\"event\":\"quantum_step_complete\",\"f\":%u,\"s\":%u,\"t\":%u,\"pages_written\":%u}\n",stats.f,stats.s,stats.t,stats.pages_written);fflush(stdout);
  }
  printf("{\"event\":\"quantum_transition\",\"quantum_before\":%u,\"quantum_after\":%u,\"acknowledged_transactions\":%d,\"prior_f\":%u,\"prior_s\":%u,\"prior_t\":%u}\n",quantum,quantum_after,tx,stats.f,stats.s,stats.t);fflush(stdout);
  quantum=quantum_after;
  fault_enabled=strcmp(fault_site,"generation_reuse")!=0;
  for(i=0;i<8192;i++){
    active_stats=&stats;active_quantum=quantum;rc=sqlite3_wal_checkpoint_quantum(writer,"main",quantum,&stats);if(rc!=SQLITE_OK)goto done;
    if(stats.entered){printf("{\"event\":\"quantum_step_complete\",\"f\":%u,\"s\":%u,\"t\":%u,\"pages_written\":%u}\n",stats.f,stats.s,stats.t,stats.pages_written);fflush(stdout);}
    if(stats.entered && stats.t==stats.s)break;
    if(!stats.entered){rc=SQLITE_ERROR;goto done;}
  }
  if(i==8192){rc=SQLITE_ERROR;goto done;}
  if(!strcmp(fault_site,"generation_reuse")){
    printf("{\"event\":\"quantum_drain_complete\",\"t\":%u,\"s\":%u,\"acknowledged_transactions\":%d}\n",stats.t,stats.s,tx);fflush(stdout);
    active_stats=0;fault_enabled=1;
    rc=sqlite3_wal_checkpoint_v2(writer,"main",SQLITE_CHECKPOINT_TRUNCATE,&nlog,&nckpt);
  }
  /* A successful ordinary return cannot fill a missing injection case. */
  if(rc==SQLITE_OK)rc=SQLITE_ERROR;
done:
  printf("{\"event\":\"fixture_returned_without_required_sigkill\",\"rc\":%d}\n",rc);fflush(stdout);
  fault_enabled=0;sqlite3_oskt_quantum_fault_hook(0,0);
  if(reader)sqlite3_close(reader);if(writer)sqlite3_close(writer);
  return 1;
}
