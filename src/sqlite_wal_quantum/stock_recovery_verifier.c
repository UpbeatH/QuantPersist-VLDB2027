/* Link this verifier only with the original, hash-verified sqlite3.c.
 * No private quantum API, patched header, or patched SQLite object is used. */
#define _POSIX_C_SOURCE 200809L
#include "sqlite3.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <signal.h>
#include <string.h>
#include <sys/prctl.h>
#include <unistd.h>

#define PAYLOAD_BYTES 4096
#define LIVE_ROWS 16
#define WORKSPACE "/mnt/nvme1/oskt_4rp_workspace/"
static uint64_t fnv(uint64_t h,const unsigned char *p,int n){
  int i;for(i=0;i<n;i++){h^=p[i];h*=UINT64_C(1099511628211);}return h;
}
static void payload(unsigned char *p,unsigned int seed,int tx,int ordinal){
  uint32_t x=seed ^ ((uint32_t)tx*UINT32_C(2654435761)) ^ ((uint32_t)ordinal*UINT32_C(2246822519));
  int i;for(i=0;i<PAYLOAD_BYTES;i++){x=x*UINT32_C(1664525)+UINT32_C(1013904223);p[i]=(unsigned char)(x>>24);}
}
static void hash_text(char *out,uint64_t h){snprintf(out,17,"%016llx",(unsigned long long)h);}
static int scalar(sqlite3 *db,const char *text,sqlite3_int64 *out){
  sqlite3_stmt *s=0;int rc=sqlite3_prepare_v2(db,text,-1,&s,0);
  if(rc==SQLITE_OK){rc=sqlite3_step(s);if(rc==SQLITE_ROW){*out=sqlite3_column_int64(s,0);rc=SQLITE_OK;}}
  {int r=sqlite3_finalize(s);if(rc==SQLITE_OK)rc=r;}return rc;
}
static int exact_text(sqlite3_stmt *s,int col,const char *wanted){
  const unsigned char *text=sqlite3_column_text(s,col);
  return text && sqlite3_column_bytes(s,col)==(int)strlen(wanted) && !strcmp((const char *)text,wanted);
}
int main(int argc,char **argv){
  sqlite3 *db=0;sqlite3_stmt *integrity=0,*txs=0,*items=0,*live=0;
  unsigned int seed,versions[LIVE_ROWS]={0};int last_tx[LIVE_ROWS]={0},last_ordinal[LIVE_ROWS]={0};
  char last_checksum[LIVE_ROWS][17];unsigned char expected[PAYLOAD_BYTES];
  sqlite3_int64 stored_seed=-1,orphans=-1;int rc=SQLITE_ERROR,integrity_ok=0;
  int transaction_count=0,partial=0,previous=0,id,live_count=0;
  if(argc!=3 || strncmp(argv[1],WORKSPACE,strlen(WORKSPACE)) || strstr(argv[1],".."))return 64;
  {pid_t parent=getppid();if(parent<=1 || prctl(PR_SET_PDEATHSIG,SIGKILL) || getppid()!=parent)return 69;}
  seed=(unsigned int)strtoul(argv[2],0,10);
  if(strcmp(sqlite3_libversion(),"3.51.3"))return 65;
  for(id=0;id<LIVE_ROWS;id++)strcpy(last_checksum[id],"0000000000000000");
  rc=sqlite3_open_v2(argv[1],&db,SQLITE_OPEN_READWRITE|SQLITE_OPEN_FULLMUTEX,0);if(rc!=SQLITE_OK)goto done;
  rc=sqlite3_prepare_v2(db,"PRAGMA integrity_check",-1,&integrity,0);if(rc!=SQLITE_OK)goto done;
  rc=sqlite3_step(integrity);
  if(rc!=SQLITE_ROW || !exact_text(integrity,0,"ok")){rc=SQLITE_ERROR;goto done;}
  rc=sqlite3_step(integrity);if(rc!=SQLITE_DONE){rc=SQLITE_ERROR;goto done;}
  integrity_ok=1;
  rc=scalar(db,"SELECT seed FROM metadata",&stored_seed);if(rc!=SQLITE_OK || stored_seed!=(sqlite3_int64)seed){rc=SQLITE_ERROR;goto done;}
  rc=sqlite3_prepare_v2(db,"SELECT txid,nrows,checksum FROM transactions ORDER BY txid",-1,&txs,0);if(rc!=SQLITE_OK)goto done;
  rc=sqlite3_prepare_v2(db,"SELECT ordinal,checksum,payload FROM items WHERE txid=?1 ORDER BY ordinal",-1,&items,0);if(rc!=SQLITE_OK)goto done;
  while((rc=sqlite3_step(txs))==SQLITE_ROW){
    int tx=sqlite3_column_int(txs,0),nrows=sqlite3_column_int(txs,1),count=0,bad=0,step;
    uint64_t aggregate=UINT64_C(14695981039346656037);char aggregate_text[17];
    if(tx<=0 || tx!=previous+1 || nrows!=2+(int)((seed+(unsigned int)tx*17U)%7U))bad=1;
    previous=tx;transaction_count++;
    rc=sqlite3_bind_int(items,1,tx);if(rc!=SQLITE_OK)goto done;
    while((step=sqlite3_step(items))==SQLITE_ROW){
      int ordinal=sqlite3_column_int(items,0),size=sqlite3_column_bytes(items,2);
      const unsigned char *bytes=sqlite3_column_blob(items,2);char checksum_text[17];
      if(tx<=0 || ordinal<0 || ordinal!=count || size!=PAYLOAD_BYTES || !bytes){bad=1;count++;continue;}
      payload(expected,seed,tx,ordinal);
      if(memcmp(expected,bytes,PAYLOAD_BYTES))bad=1;
      hash_text(checksum_text,fnv(UINT64_C(14695981039346656037),bytes,PAYLOAD_BYTES));
      if(!exact_text(items,1,checksum_text))bad=1;
      aggregate=fnv(aggregate,bytes,PAYLOAD_BYTES);
      id=(tx+ordinal+(int)(seed%LIVE_ROWS))%LIVE_ROWS;
      versions[id]++;last_tx[id]=tx;last_ordinal[id]=ordinal;strcpy(last_checksum[id],checksum_text);
      count++;
    }
    if(step!=SQLITE_DONE){rc=step;goto done;}
    rc=sqlite3_reset(items);if(rc!=SQLITE_OK)goto done;
    hash_text(aggregate_text,aggregate);
    if(count!=nrows || !exact_text(txs,2,aggregate_text))bad=1;
    if(bad)partial++;
    printf("{\"event\":\"verified_transaction\",\"txid\":%d,\"rows\":%d,\"checksum\":\"%s\",\"complete\":%s}\n",
            tx,count,aggregate_text,bad?"false":"true");
  }
  if(rc!=SQLITE_DONE)goto done;
  rc=scalar(db,"SELECT count(*) FROM items LEFT JOIN transactions USING(txid) WHERE transactions.txid IS NULL",&orphans);
  if(rc!=SQLITE_OK)goto done;
  if(orphans)partial++;
  rc=sqlite3_prepare_v2(db,"SELECT id,version,last_tx,checksum,payload FROM live ORDER BY id",-1,&live,0);if(rc!=SQLITE_OK)goto done;
  while((rc=sqlite3_step(live))==SQLITE_ROW){
    const unsigned char *bytes=sqlite3_column_blob(live,4);
    id=sqlite3_column_int(live,0);
    if(id!=live_count || id<0 || id>=LIVE_ROWS){partial++;live_count++;continue;}
    if((unsigned int)sqlite3_column_int(live,1)!=versions[id] || sqlite3_column_int(live,2)!=last_tx[id] ||
       !exact_text(live,3,last_checksum[id]) || sqlite3_column_bytes(live,4)!=PAYLOAD_BYTES || !bytes)partial++;
    else{
      if(versions[id])payload(expected,seed,last_tx[id],last_ordinal[id]);else memset(expected,0,sizeof(expected));
      if(memcmp(expected,bytes,PAYLOAD_BYTES))partial++;
    }
    live_count++;
  }
  if(rc!=SQLITE_DONE)goto done;
  if(live_count!=LIVE_ROWS)partial++;
  rc=partial ? SQLITE_ERROR : SQLITE_OK;
done:
  if(integrity){int r=sqlite3_finalize(integrity);if(rc==SQLITE_OK)rc=r;}
  if(txs){int r=sqlite3_finalize(txs);if(rc==SQLITE_OK)rc=r;}
  if(items){int r=sqlite3_finalize(items);if(rc==SQLITE_OK)rc=r;}
  if(live){int r=sqlite3_finalize(live);if(rc==SQLITE_OK)rc=r;}
  if(db){int r=sqlite3_close(db);if(rc==SQLITE_OK)rc=r;}
  printf("{\"event\":\"verification_summary\",\"status\":\"%s\",\"rc\":%d,\"integrity_check\":\"%s\","
         "\"transaction_count\":%d,\"partial_transactions\":%d,\"sqlite_version\":\"%s\",\"source_id\":\"%s\"}\n",
         rc==SQLITE_OK?"PASS":"FAILED",rc,integrity_ok?"ok":"FAILED",transaction_count,partial,
         sqlite3_libversion(),sqlite3_sourceid());fflush(stdout);
  return rc==SQLITE_OK?0:1;
}
