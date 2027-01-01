/* Open-loop SQLite benchmark. The checkpoint callback only receives engine state. */
#define _GNU_SOURCE
#include "qp.h"
#include <math.h>
#ifdef QP_SPLIT
void qp_vfs(const char*,const char*,int);
uint64_t qp_lines(void);
uint64_t qp_fences(void);
void qp_allocate(const char*,int);
#endif
#include <stdatomic.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <pthread.h>
#include <time.h>
#include <errno.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#include <spawn.h>
#include <sys/wait.h>
#include <inttypes.h>
#define NS UINT64_C(1000000000)
#define CHECK(x) do { if(!(x)) {fprintf(stderr,"check failed line %d: %s (%s)\n",__LINE__,#x,strerror(errno));exit(2);} } while(0)
typedef uint64_t U;
static U now(void){
  struct timespec t;CHECK(clock_gettime(CLOCK_MONOTONIC,&t)==0);
  return (U)t.tv_sec*NS+t.tv_nsec;
}
static void due(U ts){
  struct timespec t={ts/NS,ts%NS};
  int rc;
  do rc=clock_nanosleep(CLOCK_MONOTONIC,TIMER_ABSTIME,&t,0); while(rc==EINTR);
  CHECK(!rc);
}
static double *zcdf; static U zrows;
static void zipf_init(double theta,U n){
  zrows=n;zcdf=malloc(n*sizeof*zcdf);CHECK(zcdf && (n&(n-1))==0);
  double c=0;for(U i=0;i<n;i++){c+=pow((double)(i+1),-theta);zcdf[i]=c;}
  for(U i=0;i<n;i++)zcdf[i]/=c;
}
static U rng(U *s){
  U z=(*s+=UINT64_C(0x9e3779b97f4a7c15));
  z=(z^(z>>30))*UINT64_C(0xbf58476d1ce4e5b9);
  z=(z^(z>>27))*UINT64_C(0x94d049bb133111eb);
  return z^(z>>31);
}
/* rank by inverse CDF, then a fixed odd-multiplier bijection so hot rows are not adjacent */
static U pick(U *state,U rows){
  U z=rng(state);
  if(!zcdf)return z%rows;
  double u=(double)(z>>11)*0x1.0p-53;
  U lo=0,hi=zrows-1;
  while(lo<hi){U m=(lo+hi)/2;if(zcdf[m]<u)lo=m+1;else hi=m;}
  return (lo*UINT64_C(2654435761))&(zrows-1);
}
static void sql(sqlite3 *db,const char *q){
  if(sqlite3_exec(db,q,0,0,0)!=SQLITE_OK){
    fprintf(stderr,"%s: %s\n",q,sqlite3_errmsg(db));exit(3);
  }
}
static sqlite3_stmt *prep(sqlite3 *db,const char *q){
  sqlite3_stmt *s=0;CHECK(!sqlite3_prepare_v2(db,q,-1,&s,0));return s;
}
static sqlite3 *conn(int ro){
  sqlite3 *d=0;
  int flags=ro?SQLITE_OPEN_READONLY:SQLITE_OPEN_READWRITE;
  CHECK(sqlite3_open_v2(getenv("DB_PATH"),&d,flags|SQLITE_OPEN_FULLMUTEX,0)==SQLITE_OK);
  CHECK(!sqlite3_busy_timeout(d,15000));
  sql(d,"PRAGMA synchronous=FULL; PRAGMA cache_size=-32768; PRAGMA wal_autocheckpoint=0; PRAGMA mmap_size=0;");
  return d;
}
static FILE *file(const char* name,const char* mode){
  FILE *f=fopen(name,mode);CHECK(f);return f;
}
static int env(const char *name){const char *s=getenv(name);CHECK(s);return atoi(s);}
static int threshold,quantum,period_ms,dual_log;
static _Atomic int finish;
static U origin;
static _Thread_local int frames;
static FILE *steps;
static void step(sqlite3 *db,int mode){
  Measure m;
  int rc=qp_step(db,quantum,&m);
  CHECK(fprintf(steps,"%d,%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%d,%d,%d,%d,%d,%d,%d\n",
      mode,m.start,m.end,m.scan,m.rw,m.sync,m.pages,m.syncs,m.asyncs,m.lock_ns,
      m.log,m.done,m.rc,m.oversized,m.attempted,m.before,m.limit)>0);
  CHECK(rc==SQLITE_OK || rc==SQLITE_BUSY);
}
static int trigger(void *ctx,sqlite3 *db,const char *schema,int n){
  (void)ctx;(void)schema;
  frames=n;
  if(!period_ms && n>=threshold)step(db,0);
  return SQLITE_OK;
}
static int snapshot_frames(sqlite3 *db,int *log,int *done){
  sqlite3_stmt *s=prep(db,"PRAGMA main.wal_checkpoint(NOOP)");
  CHECK(sqlite3_step(s)==SQLITE_ROW);
  int busy=sqlite3_column_int(s,0);
  *log=sqlite3_column_int(s,1); *done=sqlite3_column_int(s,2);
  CHECK(sqlite3_step(s)==SQLITE_DONE);CHECK(!sqlite3_finalize(s));
  return busy?SQLITE_BUSY:SQLITE_OK;
}
static void *background(void *opaque){
  sqlite3 *db=opaque;
  U t=origin, delta=period_ms*UINT64_C(1000000);
  FILE *polls=file("polls.csv","wx");
  fprintf(polls,"planned,start,end,rc,log,done\n");
  for(;;){
    t+=delta;
    due(t);
    if(atomic_load(&finish))break;
    int log=-1,done=-1;
    U st=now();
    int rc=snapshot_frames(db,&log,&done);
    fprintf(polls,"%"PRIu64",%"PRIu64",%"PRIu64",%d,%d,%d\n",t,st,now(),rc,log,done);
    CHECK(!rc||rc==SQLITE_BUSY);
    if(!rc && log>=threshold && done<log)step(db,1);
    U end=now();
    if(end>t+delta)t+=((end-t)/delta)*delta;
  }
  CHECK(!fclose(polls));return NULL;
}
static void *reader(void *opaque){
  sqlite3 *d=opaque;
  FILE *f=file("pins.csv","wx");
  fprintf(f,"planned,acquired,release_start,released,scanned,full_scans\n");
  int pins=env("PINS"),active=env("ACTIVE");
  U hold=(U)env("HOLD")*NS;
  U next=origin+5*NS+strtoull(getenv("OFFSET_NS"),0,10);
  sqlite3_stmt *scan=prep(d,"SELECT version,payload FROM kv NOT INDEXED");
  for(int j=0;j<pins;j++){
    due(next);
    sql(d,"BEGIN; SELECT version FROM kv WHERE id=0");
    U got=now(),deadline=got+hold,scanned=0,loops=0;
    if(active){
      do{
        int rc=sqlite3_step(scan);
        if(rc==SQLITE_ROW){CHECK(sqlite3_column_bytes(scan,1)==3960);scanned++;}
        else{ CHECK(rc==SQLITE_DONE);CHECK(!sqlite3_reset(scan));loops++; }
      }while(now()<deadline);
      CHECK(!sqlite3_reset(scan));
    }else due(deadline);
    CHECK(sqlite3_txn_state(d,"main")==SQLITE_TXN_READ);
    U r0=now();
    sql(d,"COMMIT");
    U r1=now();
    CHECK(fprintf(f,"%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64"\n",next,got,r0,r1,scanned,loops)>0);
    next=r1+5*NS;
  }
  CHECK(!sqlite3_finalize(scan)); CHECK(!fclose(f));return NULL;
}
typedef struct { U i,planned,dispatch,start,commit,end,closed; int log; } Request;
static sqlite3_stmt *writer(sqlite3 *db){
  if(dual_log){
    char q[128];
    /* Official wal2 computes the eligible rotation size in frames from
       journal_size_limit. Match the 64-frame gate rather than the default 1000. */
    sqlite3_stmt *ps=prep(db,"PRAGMA page_size");
    CHECK(sqlite3_step(ps)==SQLITE_ROW);
    int n=32+threshold*(sqlite3_column_int(ps,0)+24);
    CHECK(!sqlite3_finalize(ps));
    snprintf(q,sizeof q,"PRAGMA journal_size_limit=%d",n);
    ps=prep(db,q);
    CHECK(sqlite3_step(ps)==SQLITE_ROW && sqlite3_column_int(ps,0)==n);
    CHECK(!sqlite3_finalize(ps));
  }
  sqlite3_wal_hook(db,trigger,NULL);
  return prep(db,"UPDATE kv SET version=version+1,payload=?1 WHERE id=?2");
}
static void commit(sqlite3 *db,sqlite3_stmt *stmt,U state,U rows,Request *r){
  unsigned char p[3960];memset(p,0x3c,sizeof p);
  p[0]=r->i&255;
  frames=-1;
  r->start=now();
  sql(db,"BEGIN IMMEDIATE");
  for(int j=0;j<3;j++){
    CHECK(!sqlite3_bind_blob(stmt,1,p,sizeof p,SQLITE_STATIC));
    CHECK(!sqlite3_bind_int64(stmt,2,pick(&state,rows)));
    CHECK(sqlite3_step(stmt)==SQLITE_DONE && sqlite3_changes(db)==1);
    CHECK(!sqlite3_reset(stmt));CHECK(!sqlite3_clear_bindings(stmt));
  }
  r->commit=now();
  sql(db,"COMMIT");
  r->end=now();r->closed=r->end;
  /* The official wal2 callback is suppressed until there is an
     inactive, checkpointable log. -1 means no notification. */
  r->log=frames;CHECK(frames>0 || (dual_log && frames==-1));
}
static void record(FILE *f,Request *r){
  CHECK(fprintf(f,"%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%"PRIu64",%d,%d\n",
    r->i,r->planned,r->dispatch,r->start,r->commit,r->end,r->closed,r->log,(int)getpid())>0);
}
static int child(char **av){
  Request r={.i=strtoull(av[1],0,10),.planned=strtoull(av[2],0,10),.dispatch=strtoull(av[3],0,10)};
  steps=file("steps.csv","a");
  sqlite3 *db=conn(0);
  sqlite3_stmt *st=writer(db);
  commit(db,st,strtoull(av[4],0,10),env("ROWS"),&r);
  CHECK(!sqlite3_finalize(st)); CHECK(!sqlite3_close(db));
  r.closed=now();
  FILE *f=file("requests.csv","a");
  record(f,&r);
  CHECK(!fclose(f));CHECK(!fclose(steps));return 0;
}
static pid_t spawn_tx(Request *r,U state){
  char buf[4][32];U args[4]={r->i,r->planned,r->dispatch,state};
  for(int j=0;j<4;j++)snprintf(buf[j],32,"%"PRIu64,args[j]);
  char *args2[]={"v102-tx",buf[0],buf[1],buf[2],buf[3],NULL};
  pid_t pid;CHECK(!posix_spawn(&pid,"/proc/self/exe",NULL,NULL,args2,environ));return pid;
}
static void reap(void){
  int rc;pid_t p;
  do p=waitpid(-1,&rc,0);while(p<0 && errno==EINTR);
  CHECK(p>0 && WIFEXITED(rc) && WEXITSTATUS(rc)==0);
}
int main(int argc,char **av){
  dual_log=env("WAL2");threshold=env("THRESHOLD");quantum=env("Q");period_ms=env("CADENCE");
#ifdef QP_SPLIT
  const char *target=getenv("WAL_TARGET");
  if(target)qp_vfs(getenv("DB_PATH"),target,env("PMEM"));
#endif
  if(argc==5)return child(av);
  CHECK(argc==1 && threshold>0);
  int children=env("PROCESSES"),rate=env("RATE"),rows=env("ROWS");
  int seed=env("SEED");
  if(getenv("ZIPF") && atoi(getenv("ZIPF"))>0){CHECK(!children);zipf_init(atoi(getenv("ZIPF"))/1000.0,rows);}
  U state=((U)seed*UINT64_C(0xbf58476d1ce4e5b9))^UINT64_C(0x94d049bb133111eb);
  U duration=(U)(5+env("PINS")*(env("HOLD")+5))*NS+strtoull(getenv("OFFSET_NS"),0,10);
  U n=(duration*rate+NS-1)/NS;
  FILE *f=file("requests.csv","wx");
  fprintf(f,"i,planned,dispatch,start,commit,end,closed,log,pid\n");
  steps=file("steps.csv","wx");
  fprintf(steps,"mode,start,end,scan,rw,sync,pages,syncs,asyncs,lock_ns,log,done,rc,oversized,attempted,before,limit\n");
  sqlite3 *wr=conn(0);
  int wal2=env("WAL2");
  sql(wr,"PRAGMA journal_mode=DELETE");
#ifdef QP_SPLIT
  if(target && env("PMEM"))qp_allocate(target,wal2);
#endif
  sql(wr,wal2?"PRAGMA journal_mode=WAL2":"PRAGMA journal_mode=WAL");
  sqlite3_stmt *mode=prep(wr,"PRAGMA journal_mode");
  CHECK(sqlite3_step(mode)==SQLITE_ROW);
  CHECK(!strcmp((char*)sqlite3_column_text(mode,0),wal2?"wal2":"wal"));
  CHECK(!sqlite3_finalize(mode));
  sql(wr,"SELECT version FROM kv WHERE id=0");
  sqlite3 *rd=conn(1);
  sql(rd,"SELECT version FROM kv WHERE id=0");
  sqlite3 *bg=NULL;
  sqlite3_stmt *st=NULL;
  if(period_ms){bg=conn(0);sql(bg,"SELECT version FROM kv WHERE id=0");}
  if(children){
    CHECK(!fclose(f));CHECK(!fclose(steps));
    CHECK(!sqlite3_close(wr));wr=NULL;
  }else st=writer(wr);
  pthread_t pin,bthread;
  origin=now();
  CHECK(!pthread_create(&pin,NULL,reader,rd));
  if(bg)CHECK(!pthread_create(&bthread,NULL,background,bg));
  int live=0;
  for(U i=0;i<n;i++){
    Request r={.i=i,.planned=origin+i*NS/rate};
    due(r.planned);
    if(children && live>=children){reap();live--;}
    r.dispatch=now();
    if(children){spawn_tx(&r,state);live++;}
    else {commit(wr,st,state,rows,&r);record(f,&r);}
    for(int j=0;j<3;j++)rng(&state);
  }
  while(live>0){reap();live--;}
  U completed=now();
  atomic_store(&finish,1);
  if(bg){CHECK(!pthread_join(bthread,NULL));CHECK(!sqlite3_close(bg));}
  CHECK(!pthread_join(pin,NULL));
  if(children){steps=file("steps.csv","a");wr=conn(0);sql(wr,"SELECT version FROM kv WHERE id=0");}
  else{CHECK(!fclose(f));CHECK(!sqlite3_finalize(st));}
  CHECK(!sqlite3_close(rd));
  int last=-1,done=-1;
  CHECK(!snapshot_frames(wr,&last,&done));
  int left=last-done;
  while(!wal2 && left>0){
    step(wr,2);
    CHECK(!snapshot_frames(wr,&last,&done));
    CHECK(last-done<left);left=last-done;
  }
  CHECK(!fclose(steps)); CHECK(!sqlite3_close(wr));
  U drained=now();
#ifdef QP_SPLIT
  if(target){
    FILE *p=file("persistence.json","wx");
    fprintf(p,"{\"lines\":%"PRIu64",\"fences\":%"PRIu64"}\n",qp_lines(),qp_fences());
    CHECK(!fclose(p));if(env("PMEM"))CHECK(qp_lines() && qp_fences());
  }
#endif
  /* The timed interval and drain ended. Check the whole file outside
     the workload group so validation does not repeatedly evict its own pages. */
  if(getenv("VERIFY_PROCS")){
    FILE *target=file(getenv("VERIFY_PROCS"),"w");
    CHECK(fprintf(target,"%d\n",getpid())>0);CHECK(!fclose(target));
    int fd=open(getenv("DB_PATH"),O_RDONLY);
    CHECK(fd>=0);
    char *buf=malloc(1024*1024);CHECK(buf);
    ssize_t got;
    while((got=read(fd,buf,1024*1024))>0){}
    CHECK(got==0);free(buf);CHECK(!close(fd));
  }
  sqlite3 *verify=conn(1);
  sqlite3_stmt *s=prep(verify,"PRAGMA integrity_check");
  CHECK(sqlite3_step(s)==SQLITE_ROW && !strcmp((char*)sqlite3_column_text(s,0),"ok"));
  CHECK(sqlite3_step(s)==SQLITE_DONE);CHECK(!sqlite3_finalize(s));
  s=prep(verify,"SELECT COUNT(*),SUM(version) FROM kv");
  CHECK(sqlite3_step(s)==SQLITE_ROW);
  U total=sqlite3_column_int64(s,1);
  fprintf(stderr,"rows=%d sum=%"PRIu64" expected=%"PRIu64"\n",sqlite3_column_int(s,0),total,n*3);
  CHECK(sqlite3_column_int(s,0)==rows && total==3*n);
  CHECK(!sqlite3_finalize(s));CHECK(!sqlite3_close(verify));
  FILE *summary=file("completed.json","wx");
  fprintf(summary,"{\"origin\":%"PRIu64",\"completed\":%"PRIu64",\"drained\":%"PRIu64",\"requests\":%"PRIu64",\"changes\":%"PRIu64",\"integrity\":\"ok\",\"passive_residual\":%d,\"lib\":\"%s\"}\n",
    origin,completed,drained,n,total,left,sqlite3_libversion());
  CHECK(!fclose(summary));return 0;
}
