/* Nonzero-reader-safe-prefix and shrink/grow mechanism checks.
 * No SIGKILL, no performance timing, and no system configuration changes.
 * All paths must be fresh children of the private remote NVMe workspace. */
#define _POSIX_C_SOURCE 200809L
#include "quantum_api.h"
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define NROWS 16
#define PAYLOAD_BYTES 4096
#define PREFIX_TX 12
#define TOTAL_TX 24
#define WORKSPACE "/mnt/nvme1/oskt_4rp_workspace/"
static unsigned int snapshot_ordinal;

static int sql(sqlite3 *db,const char *text){
  char *error=0;int rc=sqlite3_exec(db,text,0,0,&error);
  if(rc!=SQLITE_OK)fprintf(stderr,"SQL rc=%d %s\n",rc,error?error:"unknown");
  sqlite3_free(error);return rc;
}
static int scalar(sqlite3 *db,const char *text,int *out){
  sqlite3_stmt *s=0;int rc=sqlite3_prepare_v2(db,text,-1,&s,0);
  if(rc==SQLITE_OK){rc=sqlite3_step(s);if(rc==SQLITE_ROW){*out=sqlite3_column_int(s,0);rc=SQLITE_OK;}}
  {int r=sqlite3_finalize(s);if(rc==SQLITE_OK)rc=r;}return rc;
}
static void payload(unsigned char *out,int tx,int ordinal){
  int i;for(i=0;i<PAYLOAD_BYTES;i++)out[i]=(unsigned char)((tx*7+ordinal*13+i)&255);
}
static int verify_kv(sqlite3 *db,int transactions){
  sqlite3_stmt *s=0;unsigned char expected[PAYLOAD_BYTES];
  int versions[NROWS]={0},last_tx[NROWS]={0},last_ordinal[NROWS]={0};
  int i,j,id,count=0,rc;
  for(i=1;i<=transactions;i++)for(j=0;j<3;j++){
    id=(i+j)%8;versions[id]++;last_tx[id]=i;last_ordinal[id]=j;
  }
  rc=sqlite3_prepare_v2(db,"SELECT id,version,last_tx,payload FROM kv ORDER BY id",-1,&s,0);
  if(rc!=SQLITE_OK)return rc;
  while((rc=sqlite3_step(s))==SQLITE_ROW){
    const void *actual=sqlite3_column_blob(s,3);id=sqlite3_column_int(s,0);
    if(id!=count || id<0 || id>=NROWS || sqlite3_column_int(s,1)!=versions[id] ||
       sqlite3_column_int(s,2)!=last_tx[id] || sqlite3_column_bytes(s,3)!=PAYLOAD_BYTES || !actual){rc=SQLITE_ERROR;break;}
    if(last_tx[id])payload(expected,last_tx[id],last_ordinal[id]);else memset(expected,0,sizeof(expected));
    if(memcmp(actual,expected,PAYLOAD_BYTES)){rc=SQLITE_ERROR;break;}
    count++;
  }
  if(rc==SQLITE_DONE)rc=count==NROWS?SQLITE_OK:SQLITE_ERROR;
  {int r=sqlite3_finalize(s);if(rc==SQLITE_OK)rc=r;}return rc;
}
static int integrity(sqlite3 *db){
  sqlite3_stmt *s=0;int rc=sqlite3_prepare_v2(db,"PRAGMA integrity_check",-1,&s,0);
  if(rc==SQLITE_OK){
    rc=sqlite3_step(s);
    if(rc!=SQLITE_ROW || !sqlite3_column_text(s,0) || strcmp((const char *)sqlite3_column_text(s,0),"ok"))rc=SQLITE_ERROR;
    else rc=sqlite3_step(s)==SQLITE_DONE?SQLITE_OK:SQLITE_ERROR;
  }
  {int r=sqlite3_finalize(s);if(rc==SQLITE_OK)rc=r;}return rc;
}
static int update_transaction(sqlite3 *db,int tx){
  sqlite3_stmt *s=0;unsigned char bytes[PAYLOAD_BYTES];int rc,j;
  rc=sql(db,"BEGIN IMMEDIATE");if(rc!=SQLITE_OK)return rc;
  rc=sqlite3_prepare_v2(db,"UPDATE kv SET version=version+1,last_tx=?1,payload=?2 WHERE id=?3",-1,&s,0);if(rc!=SQLITE_OK)goto done;
  for(j=0;j<3;j++){
    payload(bytes,tx,j);
    if((rc=sqlite3_bind_int(s,1,tx))!=SQLITE_OK || (rc=sqlite3_bind_blob(s,2,bytes,sizeof(bytes),SQLITE_TRANSIENT))!=SQLITE_OK ||
       (rc=sqlite3_bind_int(s,3,(tx+j)%8))!=SQLITE_OK)goto done;
    rc=sqlite3_step(s);if(rc!=SQLITE_DONE)goto done;
    rc=sqlite3_reset(s);if(rc!=SQLITE_OK)goto done;
  }
  rc=sqlite3_finalize(s);s=0;if(rc==SQLITE_OK)rc=sql(db,"COMMIT");
done:
  if(s)sqlite3_finalize(s);
  if(rc!=SQLITE_OK)sql(db,"ROLLBACK");return rc;
}
static unsigned int be32(const unsigned char *b){
  return ((unsigned int)b[0]<<24)|((unsigned int)b[1]<<16)|((unsigned int)b[2]<<8)|b[3];
}
/* This inspects only the owned, stable WAL after COMMIT to identify the app
 * transaction's last frame. The helper's reader-safe S still comes from SQLite.
 * Closing the separate WAL inode cannot release DB/SHM inode locks. */
static int committed_end(const char *database,unsigned int *out){
  char path[4096];unsigned char head[32],frame[24];struct stat st;unsigned int i,end=0;int fd,rc=SQLITE_OK;
  if(snprintf(path,sizeof(path),"%s-wal",database)>=(int)sizeof(path))return SQLITE_TOOBIG;
  fd=open(path,O_RDONLY);if(fd<0)return SQLITE_CANTOPEN;
  if(fstat(fd,&st) || pread(fd,head,32,0)!=32 || be32(head+8)!=4096){rc=SQLITE_CORRUPT;goto done;}
  for(i=1;(sqlite3_int64)32+(sqlite3_int64)i*4120<=st.st_size;i++){
    if(pread(fd,frame,24,32+(off_t)(i-1)*4120)!=24 || memcmp(frame+8,head+16,8)){rc=SQLITE_CORRUPT;goto done;}
    if(be32(frame+4))end=i;
  }
  if(!end)rc=SQLITE_CORRUPT;else*out=end;
done:
  close(fd);return rc;
}
/* Borrow SQLite's existing DB handle. Never open/close a second FD to the live
 * DB inode: a manual POSIX close could silently release process-wide locks. */
static int verify_materialized_prefix(sqlite3 *writer,const char *database,int expected_transactions){
  sqlite3_file *file=0;sqlite3_int64 size,offset=0;sqlite3 *copy=0;
  unsigned char block[4096];char path[4096],uri[4160];FILE *out=0;int rc;
  if(snprintf(path,sizeof(path),"%s.prefix-%03u.sqlite",database,++snapshot_ordinal)>=(int)sizeof(path))return SQLITE_TOOBIG;
  rc=sqlite3_file_control(writer,"main",SQLITE_FCNTL_FILE_POINTER,&file);if(rc!=SQLITE_OK || !file || !file->pMethods)return SQLITE_ERROR;
  rc=file->pMethods->xFileSize(file,&size);if(rc!=SQLITE_OK)return rc;
  out=fopen(path,"wbx");if(!out)return SQLITE_CANTOPEN;
  while(offset<size){
    int amount=(int)((size-offset)>(sqlite3_int64)sizeof(block)?sizeof(block):(size_t)(size-offset));
    rc=file->pMethods->xRead(file,block,amount,offset);if(rc!=SQLITE_OK)goto done;
    if(fwrite(block,1,(size_t)amount,out)!=(size_t)amount){rc=SQLITE_IOERR_WRITE;goto done;}
    offset+=amount;
  }
  if(fflush(out) || fsync(fileno(out))){rc=SQLITE_IOERR_FSYNC;goto done;}
  if(fclose(out)){out=0;return SQLITE_IOERR_CLOSE;}out=0;
  if(snprintf(uri,sizeof(uri),"file:%s?immutable=1",path)>=(int)sizeof(uri))return SQLITE_TOOBIG;
  rc=sqlite3_open_v2(uri,&copy,SQLITE_OPEN_READONLY|SQLITE_OPEN_URI|SQLITE_OPEN_FULLMUTEX,0);if(rc!=SQLITE_OK)goto done;
  rc=integrity(copy);if(rc==SQLITE_OK)rc=verify_kv(copy,expected_transactions);
done:
  if(out)fclose(out);
  if(copy){int r=sqlite3_close(copy);if(rc==SQLITE_OK)rc=r;}
  return rc;
}
static int drain(sqlite3 *db,const char *path,unsigned int quantum,int verify_copy){
  sqlite3_oskt_quantum_stats s;int i,rc;
  for(i=0;i<8192;i++){
    rc=sqlite3_wal_checkpoint_quantum(db,"main",quantum,&s);if(rc!=SQLITE_OK || s.rc!=rc)return rc==SQLITE_OK?SQLITE_ERROR:rc;
    if(!s.entered)return SQLITE_OK;
    if(s.t<=s.f || s.t>s.s || (s.t-s.f>quantum && !s.oversized_txn))return SQLITE_ERROR;
    if(verify_copy){rc=verify_materialized_prefix(db,path,TOTAL_TX);if(rc!=SQLITE_OK)return rc;}
    if(s.t==s.s)return SQLITE_OK;
  }
  return SQLITE_ERROR;
}
int main(int argc,char **argv){
  sqlite3 *writer=0,*reader=0;sqlite3_oskt_quantum_stats s;
  unsigned int ends[TOTAL_TX],live_end=0,prefix_end=0,prior=0;int rc=SQLITE_ERROR,i,j,nlog=-1,nckpt=-1;
  int expected_tx,nonzero_prefix_seen=0,steps=0,grown_pages=0,shrunk_pages=0;char text[256];
  if(argc!=2 || strncmp(argv[1],WORKSPACE,strlen(WORKSPACE)) || strstr(argv[1],"..") || access(argv[1],F_OK)==0)return 64;
  if(strcmp(sqlite3_libversion(),"3.51.3"))return 65;
  rc=sqlite3_open_v2(argv[1],&writer,SQLITE_OPEN_READWRITE|SQLITE_OPEN_CREATE|SQLITE_OPEN_FULLMUTEX,0);if(rc!=SQLITE_OK)goto done;
  rc=sql(writer,"PRAGMA page_size=4096;PRAGMA journal_mode=WAL;PRAGMA synchronous=FULL;PRAGMA wal_autocheckpoint=0;"
                "CREATE TABLE kv(id INTEGER PRIMARY KEY,version INTEGER,last_tx INTEGER,payload BLOB);BEGIN IMMEDIATE;");if(rc!=SQLITE_OK)goto done;
  for(i=0;i<NROWS;i++){
    sqlite3_snprintf(sizeof(text),text,"INSERT INTO kv VALUES(%d,0,0,zeroblob(4096))",i);
    rc=sql(writer,text);if(rc!=SQLITE_OK)goto done;
  }
  rc=sql(writer,"COMMIT");if(rc!=SQLITE_OK)goto done;
  rc=sqlite3_wal_checkpoint_v2(writer,"main",SQLITE_CHECKPOINT_TRUNCATE,&nlog,&nckpt);if(rc!=SQLITE_OK)goto done;
  rc=sqlite3_wal_checkpoint_quantum(writer,"main",1025,&s);
  if(rc!=SQLITE_RANGE || s.rc!=rc){rc=SQLITE_ERROR;goto done;}
  rc=sqlite3_wal_checkpoint_quantum(writer,"main",0,&s);
  if(rc!=SQLITE_OK || s.rc!=rc || !s.native_path){rc=SQLITE_ERROR;goto done;}
  for(i=1;i<=PREFIX_TX;i++){
    rc=update_transaction(writer,i);if(rc!=SQLITE_OK)goto done;
    rc=committed_end(argv[1],&ends[i-1]);if(rc!=SQLITE_OK)goto done;
  }
  prefix_end=ends[PREFIX_TX-1];
  rc=sqlite3_open_v2(argv[1],&reader,SQLITE_OPEN_READONLY|SQLITE_OPEN_FULLMUTEX,0);if(rc!=SQLITE_OK)goto done;
  rc=sql(reader,"BEGIN");if(rc!=SQLITE_OK)goto done;
  rc=verify_kv(reader,PREFIX_TX);if(rc!=SQLITE_OK)goto done;
  for(i=PREFIX_TX+1;i<=TOTAL_TX;i++){
    rc=update_transaction(writer,i);if(rc!=SQLITE_OK)goto done;
    rc=committed_end(argv[1],&ends[i-1]);if(rc!=SQLITE_OK)goto done;
  }
  live_end=ends[TOTAL_TX-1];
  for(i=0;i<8192;i++){
    rc=sqlite3_wal_checkpoint_quantum(writer,"main",4,&s);
    if(rc!=SQLITE_OK || s.rc!=rc){if(rc==SQLITE_OK)rc=SQLITE_ERROR;goto done;}
    if(!s.entered)break;
    if(s.s!=prefix_end || !(s.f<s.t && s.t<=s.s && s.s<live_end) || s.f!=prior ||
       (s.t-s.f>4 && !s.oversized_txn)){rc=SQLITE_ERROR;goto done;}
    if(s.f>0)nonzero_prefix_seen=1;
    expected_tx=0;for(j=0;j<TOTAL_TX;j++)if(ends[j]==s.t){expected_tx=j+1;break;}
    if(!expected_tx){rc=SQLITE_ERROR;goto done;}
    rc=verify_materialized_prefix(writer,argv[1],expected_tx);if(rc!=SQLITE_OK)goto done;
    rc=verify_kv(reader,PREFIX_TX);if(rc!=SQLITE_OK)goto done;
    rc=verify_kv(writer,TOTAL_TX);if(rc!=SQLITE_OK)goto done;
    printf("{\"event\":\"nonzero_reader_prefix\",\"f\":%u,\"s\":%u,\"t\":%u,\"live_end\":%u,\"materialized_transactions\":%d}\n",s.f,s.s,s.t,live_end,expected_tx);
    steps++;prior=s.t;if(s.t==s.s)break;
  }
  if(!nonzero_prefix_seen || !steps || prior!=prefix_end){rc=SQLITE_ERROR;goto done;}
  rc=sql(reader,"ROLLBACK");if(rc!=SQLITE_OK)goto done;
  rc=drain(writer,argv[1],4,0);if(rc!=SQLITE_OK)goto done;
  rc=verify_materialized_prefix(writer,argv[1],TOTAL_TX);if(rc!=SQLITE_OK)goto done;
  /* Private growth followed by WAL-mode VACUUM exercises a smaller committed
   * database size. No active reader is used in this separate sensitivity case. */
  rc=sql(writer,"CREATE TABLE growth(id INTEGER PRIMARY KEY,payload BLOB);BEGIN IMMEDIATE;");if(rc!=SQLITE_OK)goto done;
  for(i=0;i<128;i++){
    sqlite3_snprintf(sizeof(text),text,"INSERT INTO growth VALUES(%d,zeroblob(8192))",i);
    rc=sql(writer,text);if(rc!=SQLITE_OK)goto done;
  }
  rc=sql(writer,"COMMIT");if(rc!=SQLITE_OK)goto done;
  rc=drain(writer,argv[1],64,1);if(rc!=SQLITE_OK)goto done;
  rc=scalar(writer,"PRAGMA page_count",&grown_pages);if(rc!=SQLITE_OK)goto done;
  rc=sql(writer,"DELETE FROM growth;VACUUM");if(rc!=SQLITE_OK)goto done;
  rc=drain(writer,argv[1],64,1);if(rc!=SQLITE_OK)goto done;
  rc=scalar(writer,"PRAGMA page_count",&shrunk_pages);if(rc!=SQLITE_OK || shrunk_pages>=grown_pages){rc=SQLITE_ERROR;goto done;}
  rc=verify_kv(writer,TOTAL_TX);if(rc==SQLITE_OK)rc=integrity(writer);
done:
  if(reader){int r=sqlite3_close(reader);if(rc==SQLITE_OK)rc=r;}
  if(writer){int r=sqlite3_close(writer);if(rc==SQLITE_OK)rc=r;}
  printf("{\"status\":\"%s\",\"rc\":%d,\"nonzero_reader_prefix_seen\":%s,\"reader_safe_steps\":%d,"
         "\"prefix_end\":%u,\"live_end\":%u,\"grown_pages\":%d,\"shrunk_pages\":%d,\"crash_gate\":\"NOT_RUN\"}\n",
         rc==SQLITE_OK?"PASS":"FAILED",rc,nonzero_prefix_seen?"true":"false",steps,prefix_end,live_end,grown_pages,shrunk_pages);
  return rc==SQLITE_OK?0:1;
}
