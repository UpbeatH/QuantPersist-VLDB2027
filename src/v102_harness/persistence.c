/* Per-handle forwarding retains the base sqlite3_file address and method table.
   Only optional evidence collection and WAL placement change. */
#define _GNU_SOURCE
#include "sqlite3.h"
#include <unistd.h>
#include <sys/stat.h>
#include <sys/mman.h>
#include <stdint.h>
#include <string.h>
#include <time.h>
#include <stdio.h>
#include <stdlib.h>
#include <errno.h>
#include <fcntl.h>
#include <stdatomic.h>
#include "pmem_wal_mapping.h"

typedef struct {
  sqlite3_io_methods methods;
  const sqlite3_io_methods *base;
  int which,dax,final_sync;
  oskt_pmem_wal map;
} Extra;
static sqlite3_vfs instrument,*original;
static int start_extra;
static char names[2][2048],paths[2][2048];
static int is_pmem;
static FILE *events;
static uint64_t event_count;
static _Atomic uint64_t line_count,fences;
static int gate_type,gate_count;
static int test_callback;
static int negative;
static Extra *extra(sqlite3_file *f){return (Extra *)((unsigned char*)f+start_extra);}
static void record(int type,int which,int64_t offset,uint64_t n,const void *p){
  if(events){
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC,&t);
    uint64_t hdr[]={type,which,offset,n,(uint64_t)t.tv_sec*1000000000+t.tv_nsec};
    if(fwrite(hdr,sizeof(hdr),1,events)!=1 || (p&&fwrite(p,1,n,events)!=n))abort();
    ++event_count;
  }
}
void qp_events(const char *file,int omit){
  events=fopen(file,"wbx");if(!events)abort();
  negative=omit;
}
void qp_ack(int i){record(4,0,i,0,NULL);}
uint64_t qp_events_finish(void){
  if(fclose(events))abort();
  events=NULL;
  negative=0;
  return event_count;
}
void qp_trip(int type,int count){gate_type=type;gate_count=count;test_callback=1;}
static void observe(int type,int which){
  if(test_callback && type==gate_type && which==0 && --gate_count==0){
    test_callback=0;
    puts("BOUNDARY");fflush(stdout);
    if(getchar()!='G')_exit(30);
  }
}
static int io_write(sqlite3_file *f,const void *p,int n,sqlite3_int64 off){
  Extra *m=extra(f);
  int rc=m->dax?(oskt_pmem_wal_write(&m->map,p,(size_t)n,(uint64_t)off)?SQLITE_IOERR_WRITE:SQLITE_OK):
                   m->base->xWrite(f,p,n,off);
  if(!rc){
    record(1,m->which,off,n,p);
    observe(1,m->which);
  }
  return rc;
}
static int io_read(sqlite3_file *f,void *p,int n,sqlite3_int64 off){
  Extra *m=extra(f);
  int rc=oskt_pmem_wal_read(&m->map,p,(size_t)n,(uint64_t)off);
  if(rc==0)return SQLITE_OK;
  return rc<0?SQLITE_IOERR_READ:m->base->xRead(f,p,n,off);
}
static int io_sync(sqlite3_file *f,int flags){
  Extra *m=extra(f);
  /* This fixture has a fixed database size. Both tested engines request
     the terminal size at the complete frontier and synchronize next. */
  if(negative && !m->which && m->final_sync){
    m->final_sync=0;
    record(5,0,flags,0,NULL);return SQLITE_OK;
  }
  m->final_sync=0;
  int rc;
  if(m->dax){
    uint64_t before=m->map.clwb_lines;
    rc=oskt_pmem_wal_sync(&m->map)?SQLITE_IOERR_FSYNC:SQLITE_OK;
    uint64_t lines=m->map.clwb_lines-before;
    atomic_fetch_add(&line_count,lines);
    if(lines){atomic_fetch_add(&fences,1);record(6,m->which,0,lines,NULL);}
  }else rc=m->base->xSync(f,flags);
  if(!rc){record(2,m->which,flags,0,NULL);observe(2,m->which);}
  return rc;
}
static int io_truncate(sqlite3_file *f,sqlite3_int64 end){
  Extra *m=extra(f);
  int rc=m->dax?(oskt_pmem_wal_truncate(&m->map,end)?SQLITE_IOERR_TRUNCATE:SQLITE_OK):
                 m->base->xTruncate(f,end);
  if(!rc){
    if(negative && !m->which)m->final_sync=1;
    record(3,m->which,end,0,NULL);
  }
  return rc;
}
static int io_close(sqlite3_file *f){
  Extra *m=extra(f);
  int bad=m->dax && oskt_pmem_wal_close(&m->map);
  f->pMethods=m->base;
  int rc=m->base->xClose(f);
  return bad?SQLITE_IOERR_FSYNC:rc;
}
static int which_wal(const char *name){
  if(name && *paths[0]){
    for(int i=0;i<2;i++)if(!strcmp(name,names[i]))return i;
  }
  return -1;
}
static int vopen(sqlite3_vfs *v,const char *name,sqlite3_file *f,int flags,int *out){
  (void)v;
  int index=which_wal(name);
  const char *target=index<0?name:paths[index];
  int rc=original->xOpen(original,target,f,flags,out);
  if(rc || !(flags&(SQLITE_OPEN_WAL|SQLITE_OPEN_MAIN_DB)))return rc;
  Extra *m=extra(f);
  memset(m,0,sizeof(*m));
  m->base=f->pMethods;m->methods=*m->base;
  m->which=(flags&SQLITE_OPEN_WAL)?(index==1?2:1):0;
  m->methods.xWrite=io_write;
  m->methods.xTruncate=io_truncate;
  m->methods.xSync=io_sync;
  m->methods.xClose=io_close;
  if(index>=0 && is_pmem){
    if(oskt_pmem_wal_open(&m->map,target)){
      m->base->xClose(f);f->pMethods=NULL;return SQLITE_CANTOPEN;
    }
    m->dax=1;m->methods.xRead=io_read;
  }
  f->pMethods=&m->methods;
  return SQLITE_OK;
}
static int vaccess(sqlite3_vfs *v,const char *p,int kind,int *out){
  (void)v;
  int i=which_wal(p);
  return original->xAccess(original,i<0?p:paths[i],kind,out);
}
static int vdelete(sqlite3_vfs *v,const char *p,int sync){
  (void)v;
  int i=which_wal(p);
  return original->xDelete(original,i<0?p:paths[i],sync);
}
void qp_vfs(const char *db,const char *target,int pmem){
  original=sqlite3_vfs_find(NULL);
  if(!original||strcmp(original->zName,"unix"))abort();
  instrument=*original;
  start_extra=(original->szOsFile+7)&~7;
  instrument.szOsFile=start_extra+sizeof(Extra);
  instrument.zName="v102";instrument.xOpen=vopen;instrument.xAccess=vaccess;instrument.xDelete=vdelete;
  is_pmem=pmem;
  if(target && *target){
    if(strlen(target)>2000 || strlen(db)>2000 || *target!='/' || *db!='/')abort();
    for(int i=0;i<2;i++){
      snprintf(names[i],2048,"%s-wal%s",db,i?"2":"");
      snprintf(paths[i],2048,"%s%s",target,i?"2":"");
    }
  }
  if(sqlite3_vfs_register(&instrument,1))abort();
}
uint64_t qp_lines(void){return line_count;}
uint64_t qp_fences(void){return fences;}

void qp_allocate(const char *target,int wal2){
  if(!is_pmem || strcmp(target,paths[0]))abort();
  for(int i=0;i<=wal2;i++){
    int fd=open(paths[i],O_CREAT|O_EXCL|O_CLOEXEC|O_RDWR,0600);
    const size_t n=256UL<<20;
    if(fd<0 || posix_fallocate(fd,0,n))abort();
    void *map=mmap(NULL,n,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0);
    if(map==MAP_FAILED)abort();
    memset(map,0,n);
    if(msync(map,n,MS_SYNC)||munmap(map,n)||fdatasync(fd)||close(fd))abort();
  }
}
