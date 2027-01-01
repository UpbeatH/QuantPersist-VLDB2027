#ifndef OSKT_PMEM_WAL_MAPPING_H
#define OSKT_PMEM_WAL_MAPPING_H
#include <stddef.h>
#include <stdint.h>
typedef struct oskt_pmem_wal {
  int fd,directory_fd,directory_synced,metadata_pending;
  unsigned char *mapping;
  size_t length,dirty_first,dirty_end;
  uint64_t clwb_lines,sync_calls,metadata_sync_calls,directory_sync_calls;
} oskt_pmem_wal;
int oskt_pmem_wal_open(oskt_pmem_wal *,const char *);
int oskt_pmem_wal_read(oskt_pmem_wal *,void *,size_t,uint64_t);
int oskt_pmem_wal_write(oskt_pmem_wal *,const void *,size_t,uint64_t);
int oskt_pmem_wal_sync(oskt_pmem_wal *);
int oskt_pmem_wal_truncate(oskt_pmem_wal *,uint64_t);
int oskt_pmem_wal_close(oskt_pmem_wal *);
#endif
