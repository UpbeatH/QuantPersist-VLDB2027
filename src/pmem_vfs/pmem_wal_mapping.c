/* Pre-allocated ext4-dax (MAP_SHARED) user-space CLWB+SFENCE WAL mapping.
 * Requires PRAGMA synchronous=FULL because dirty byte ranges are tracked per file handle.
 */
#define _GNU_SOURCE
#include "pmem_wal_mapping.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>
#ifdef __x86_64__
#include <cpuid.h>
#include <immintrin.h>
__attribute__((target("clwb"))) static void flush_line(const void *p){_mm_clwb((void *)p);}
static int capable(void){
  unsigned a,b,c,d;
  if(!__get_cpuid(1,&a,&b,&c,&d) || ((b>>8)&255)*8!=64)return 0;
  if(!__get_cpuid_count(7,0,&a,&b,&c,&d))return 0;
  return (b&(1u<<24))!=0;
}
#else
static int capable(void){return 0;}
static void flush_line(const void *p){(void)p;}
#endif

static int remap(oskt_pmem_wal *wal,size_t length){
  void *next=0;
  if(length){
    next=mmap(0,length,PROT_READ|PROT_WRITE,MAP_SHARED,wal->fd,0);
    if(next==MAP_FAILED)return -1;
  }
  if(wal->mapping && munmap(wal->mapping,wal->length)!=0){
    int saved=errno;if(next)munmap(next,length);errno=saved;return -1;
  }
  wal->mapping=next;wal->length=length;return 0;
}

int oskt_pmem_wal_open(oskt_pmem_wal *wal,const char *path){
  static const char root[]="/mnt/pmem1_dax/oskt_4rp/";
  char copy[PATH_MAX],resolved[PATH_MAX],*slash;
  struct statx sx;struct stat st;
  int saved;
  memset(wal,0,sizeof(*wal));wal->fd=-1;wal->directory_fd=-1;wal->dirty_first=SIZE_MAX;
  if(!capable()){errno=ENOTSUP;return -1;}
  if(!path || strlen(path)>=sizeof(copy) || strncmp(path,root,sizeof(root)-1)!=0){errno=EINVAL;return -1;}
  strcpy(copy,path);slash=strrchr(copy,'/');
  if(!slash || !slash[1]){errno=EINVAL;return -1;}
  *slash=0;
  if(!realpath(copy,resolved) || strcmp(copy,resolved)!=0){errno=EINVAL;return -1;}
  /* SQLite Unix VFS must create the file first. Do not create unrelated files. */
  wal->fd=open(path,O_RDWR|O_CLOEXEC|O_NOFOLLOW);
  if(wal->fd<0)return -1;
  wal->directory_fd=open(copy,O_RDONLY|O_DIRECTORY|O_CLOEXEC|O_NOFOLLOW);
  if(wal->directory_fd<0)goto fail;
  if(fstat(wal->fd,&st)!=0)goto fail;
  if(!S_ISREG(st.st_mode) || st.st_nlink!=1 || st.st_size<0 || (uint64_t)st.st_size>SIZE_MAX){errno=EINVAL;goto fail;}
  memset(&sx,0,sizeof(sx));
  if(statx(wal->fd,"",AT_EMPTY_PATH|AT_STATX_SYNC_AS_STAT,STATX_BASIC_STATS,&sx)!=0)goto fail;
  if(!(sx.stx_attributes_mask&STATX_ATTR_DAX) || !(sx.stx_attributes&STATX_ATTR_DAX)){errno=ENOTSUP;goto fail;}
  if(remap(wal,(size_t)st.st_size)!=0)goto fail;
  wal->metadata_pending=1; /* First open persists creation metadata before ACK. */
  return 0;
fail:
  saved=errno;if(wal->directory_fd>=0)close(wal->directory_fd);
  close(wal->fd);wal->fd=wal->directory_fd=-1;errno=saved;return -1;
}

int oskt_pmem_wal_sync(oskt_pmem_wal *wal){
  size_t offset;
  if(wal->fd<0){errno=EBADF;return -1;}
  /* SQLite WAL locks serialize truncate versus dirty writer sync. Size changes
   * are checked at write/read entry, never by a syscall on this sync hot path. */
  if(wal->dirty_first!=SIZE_MAX){
    /* The final cache line may straddle EOF; do not dereference beyond EOF.
     * CLWB uses a mapped address in the dirty line, followed by SFENCE.
     */
    for(offset=wal->dirty_first&~(size_t)63;offset<wal->dirty_end;offset+=64){
      flush_line(wal->mapping+offset);wal->clwb_lines++;
    }
#ifdef __x86_64__
    _mm_sfence();
#endif
  }
  /* Only creation, growth or truncation require filesystem metadata sync.
   * No-growth mapped data persistence is CLWB+SFENCE alone. */
  if(wal->metadata_pending){
    if(fdatasync(wal->fd)!=0)return -1;
    wal->metadata_sync_calls++;
  }
  if(!wal->directory_synced){
    if(fsync(wal->directory_fd)!=0)return -1;
    wal->directory_synced=1;wal->directory_sync_calls++;
  }
  wal->metadata_pending=0;wal->sync_calls++;
  wal->dirty_first=SIZE_MAX;wal->dirty_end=0;return 0;
}

/* Return 1 for a range outside EOF so the native VFS retains its short-read
 * zero-fill contract. Read locks exclude concurrent truncate during memcpy. */
int oskt_pmem_wal_read(oskt_pmem_wal *wal,void *data,size_t length,uint64_t offset){
  struct stat current;
  if(wal->fd<0 || (!data && length)){errno=EINVAL;return -1;}
  if(offset>SIZE_MAX || length>SIZE_MAX-offset)return 1;
  if(fstat(wal->fd,&current)!=0)return -1;
  if(current.st_size<0 || (uint64_t)current.st_size>SIZE_MAX){errno=EFBIG;return -1;}
  if((size_t)current.st_size!=wal->length){
    if(wal->dirty_first!=SIZE_MAX){errno=ESTALE;return -1;}
    if(remap(wal,(size_t)current.st_size)!=0)return -1;
  }
  if(offset+length>wal->length)return 1;
  if(length)memcpy(data,wal->mapping+(size_t)offset,length);
  return 0;
}

int oskt_pmem_wal_write(oskt_pmem_wal *wal,const void *data,size_t length,uint64_t offset){
  uint64_t end;
  struct stat current;
  if(wal->fd<0 || (!data && length)){errno=EINVAL;return -1;}
  if(offset>INT64_MAX || length>(uint64_t)INT64_MAX-offset || offset>SIZE_MAX || length>SIZE_MAX-offset){errno=EFBIG;return -1;}
  if(!length)return 0;
  /* Another SQLite WAL handle may have checkpointed/truncated the same inode.
   * Never write through a stale mapping beyond the actual EOF (SIGBUS).
   */
  if(fstat(wal->fd,&current)!=0)return -1;
  if(current.st_size<0 || (uint64_t)current.st_size>SIZE_MAX){errno=EFBIG;return -1;}
  if((size_t)current.st_size!=wal->length){
    if(wal->dirty_first!=SIZE_MAX){errno=ESTALE;return -1;}
    if(remap(wal,(size_t)current.st_size)!=0)return -1;
  }
  end=offset+length;
  if(end>wal->length){
    /* Flush dirty mappings before replacing them; a failed growth preserves
     * old dirty evidence and propagates an error to the SQLite caller.
     */
    uint64_t allocation=(end+UINT64_C(1048575))&~UINT64_C(1048575);
    if(allocation>INT64_MAX || allocation>SIZE_MAX){errno=EFBIG;return -1;}
    if(oskt_pmem_wal_sync(wal)!=0 || ftruncate(wal->fd,(off_t)allocation)!=0)return -1;
    wal->metadata_pending=1;
    if(remap(wal,(size_t)allocation)!=0)return -1;
  }
  memcpy(wal->mapping+(size_t)offset,data,length);
  if((size_t)offset<wal->dirty_first)wal->dirty_first=(size_t)offset;
  if((size_t)end>wal->dirty_end)wal->dirty_end=(size_t)end;
  return 0;
}

int oskt_pmem_wal_truncate(oskt_pmem_wal *wal,uint64_t length){
  if(wal->fd<0 || length>INT64_MAX || length>SIZE_MAX){errno=EINVAL;return -1;}
  if(oskt_pmem_wal_sync(wal)!=0)return -1;
  if(ftruncate(wal->fd,(off_t)length)!=0)return -1;
  wal->metadata_pending=1;
  if(remap(wal,(size_t)length)!=0)return -1;
  return oskt_pmem_wal_sync(wal);
}

int oskt_pmem_wal_close(oskt_pmem_wal *wal){
  int result=0,saved=0;
  if(wal->fd<0)return 0;
  if(oskt_pmem_wal_sync(wal)!=0){result=-1;saved=errno;}
  if(wal->mapping && munmap(wal->mapping,wal->length)!=0 && !result){result=-1;saved=errno;}
  wal->mapping=0;wal->length=0;
  if(close(wal->fd)!=0 && !result){result=-1;saved=errno;}
  if(close(wal->directory_fd)!=0 && !result){result=-1;saved=errno;}
  wal->fd=wal->directory_fd=-1;if(result)errno=saved;return result;
}
