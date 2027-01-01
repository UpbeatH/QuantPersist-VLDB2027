/* Bounded mechanism/correctness smoke driver, not a performance benchmark.
 * Build only with the generated sqlite3_quantum.c and pinned sqlite3.h.
 * The parent executor owns any actual remote invocation and evidence paths. */
#define _POSIX_C_SOURCE 200809L
#include "quantum_api.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int sql(sqlite3 *db, const char *text){
  char *error=0;
  int rc=sqlite3_exec(db,text,0,0,&error);
  if( rc!=SQLITE_OK ) fprintf(stderr,"SQL rc=%d %s\n",rc,error ? error : "unknown");
  sqlite3_free(error);
  return rc;
}
static int integer(sqlite3 *db,const char *text,int *value){
  sqlite3_stmt *statement=0;
  int rc=sqlite3_prepare_v2(db,text,-1,&statement,0);
  if( rc==SQLITE_OK ){
    rc=sqlite3_step(statement);
    if( rc==SQLITE_ROW ){ *value=sqlite3_column_int(statement,0); rc=SQLITE_OK; }
  }
  int final_rc=sqlite3_finalize(statement);
  return rc==SQLITE_OK ? final_rc : rc;
}
int main(int argc,char **argv){
  sqlite3 *writer=0,*reader=0;
  sqlite3_stmt *update=0,*check=0;
  sqlite3_oskt_quantum_stats stats;
  int rc=SQLITE_OK,i,j,initial=-1,current=-1,nlog=-1,nckpt=-1;
  unsigned int steps=0,oversized=0,pages=0,prior=0;
  if( argc!=2 ){ fprintf(stderr,"usage: quantum_native_smoke NEW_PRIVATE_DATABASE\n"); return 64; }
  if( access(argv[1],F_OK)==0 ){ fprintf(stderr,"refusing existing database\n"); return 65; }
  if( strcmp(sqlite3_libversion(),"3.51.3")!=0 ) return 66;
  rc=sqlite3_open_v2(argv[1],&writer,SQLITE_OPEN_READWRITE|SQLITE_OPEN_CREATE|SQLITE_OPEN_FULLMUTEX,0);
  if( rc!=SQLITE_OK ) goto done;
  rc=sql(writer,"PRAGMA page_size=4096; PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;"
                 "PRAGMA wal_autocheckpoint=0; CREATE TABLE kv(id INTEGER PRIMARY KEY,version INTEGER,payload BLOB);"
                 "BEGIN IMMEDIATE;");
  if( rc!=SQLITE_OK ) goto done;
  for(i=0;i<32;i++){
    char text[128];
    sqlite3_snprintf(sizeof(text),text,"INSERT INTO kv VALUES(%d,0,zeroblob(4096))",i);
    rc=sql(writer,text); if(rc!=SQLITE_OK) goto done;
  }
  rc=sql(writer,"COMMIT"); if(rc!=SQLITE_OK) goto done;
  rc=sqlite3_wal_checkpoint_v2(writer,"main",SQLITE_CHECKPOINT_TRUNCATE,&nlog,&nckpt);
  if(rc!=SQLITE_OK) goto done;
  rc=sqlite3_open_v2(argv[1],&reader,SQLITE_OPEN_READONLY|SQLITE_OPEN_FULLMUTEX,0);
  if(rc!=SQLITE_OK) goto done;
  rc=sql(reader,"BEGIN"); if(rc!=SQLITE_OK) goto done;
  rc=integer(reader,"SELECT sum(version) FROM kv",&initial);
  if(rc!=SQLITE_OK || initial!=0){rc=SQLITE_ERROR;goto done;}
  rc=sqlite3_prepare_v2(writer,"UPDATE kv SET version=version+1,payload=zeroblob(4096) WHERE id=?1",-1,&update,0);
  if(rc!=SQLITE_OK) goto done;
  for(i=0;i<32;i++){
    rc=sql(writer,"BEGIN IMMEDIATE"); if(rc!=SQLITE_OK)goto done;
    for(j=0;j<3;j++){
      rc=sqlite3_bind_int(update,1,(i*3+j)%32); if(rc!=SQLITE_OK)goto done;
      rc=sqlite3_step(update); if(rc!=SQLITE_DONE)goto done;
      rc=sqlite3_reset(update); if(rc!=SQLITE_OK)goto done;
    }
    rc=sql(writer,"COMMIT"); if(rc!=SQLITE_OK)goto done;
  }
  rc=sqlite3_wal_checkpoint_quantum(writer,"main",4,&stats);
  if(rc!=SQLITE_OK)goto done;
  rc=integer(reader,"SELECT sum(version) FROM kv",&current);
  if(rc!=SQLITE_OK || current!=initial){rc=SQLITE_ERROR;goto done;}
  rc=sql(reader,"ROLLBACK");if(rc!=SQLITE_OK)goto done;
  for(i=0;i<1024;i++){
    rc=sqlite3_wal_checkpoint_quantum(writer,"main",4,&stats);
    if(rc!=SQLITE_OK)goto done;
    if(!stats.entered)break;
    if(stats.t<=stats.f || stats.f!=prior || stats.attempted_after<stats.t ||
       (stats.t-stats.f>4 && !stats.oversized_txn)) {rc=SQLITE_ERROR;goto done;}
    printf("{\"event\":\"quantum_step\",\"f\":%u,\"s\":%u,\"t\":%u,\"pages\":%u,\"oversized\":%u}\n",
            stats.f,stats.s,stats.t,stats.pages_written,stats.oversized_txn);
    steps++; pages+=stats.pages_written; oversized+=stats.oversized_txn; prior=stats.t;
    if(stats.t==stats.s)break;
  }
  if(!steps || i==1024){rc=SQLITE_ERROR;goto done;}
  rc=integer(writer,"SELECT sum(version) FROM kv",&current);
  if(rc!=SQLITE_OK || current!=96){rc=SQLITE_ERROR;goto done;}
  rc=sqlite3_prepare_v2(writer,"PRAGMA integrity_check",-1,&check,0);
  if(rc!=SQLITE_OK)goto done;
  rc=sqlite3_step(check);
  if(rc!=SQLITE_ROW || strcmp((const char *)sqlite3_column_text(check,0),"ok")!=0){rc=SQLITE_ERROR;goto done;}
  rc=SQLITE_OK;
done:
  if(check){int r=sqlite3_finalize(check);if(rc==SQLITE_OK)rc=r;}
  if(update){int r=sqlite3_finalize(update);if(rc==SQLITE_OK)rc=r;}
  if(reader){int r=sqlite3_close(reader);if(rc==SQLITE_OK)rc=r;}
  if(writer){int r=sqlite3_close(writer);if(rc==SQLITE_OK)rc=r;}
  printf("{\"status\":\"%s\",\"rc\":%d,\"steps\":%u,\"pages\":%u,\"oversized\":%u,"
         "\"sqlite_version\":\"%s\",\"source_id\":\"%s\",\"crash_gate\":\"NOT_RUN\"}\n",
         rc==SQLITE_OK?"PASS":"FAILED",rc,steps,pages,oversized,sqlite3_libversion(),sqlite3_sourceid());
  return rc==SQLITE_OK?0:1;
}
