#ifndef OSKT_QUANTUM_API_H
#define OSKT_QUANTUM_API_H
#include "sqlite3.h"

/* This is a private research API, not an upstream SQLite interface. */
typedef struct sqlite3_oskt_quantum_stats {
  unsigned int f, s, t;
  unsigned int attempted_before, attempted_after;
  unsigned int salt[2];
  unsigned int scanned_headers, page_versions, pages_written;
  unsigned int oversized_txn, native_path, entered;
  unsigned int durable_frame, wal_sync_skipped;
  int outcome, rc;
} sqlite3_oskt_quantum_stats;

/* Outcomes: 0 blocked/no progress, 1 ready, 2 oversized transaction,
 * 3 native recovery required, 4 generation changed, 5 I/O or corruption error.
 * quantum=0 invokes the unchanged native PASSIVE checkpoint path. */
int sqlite3_wal_checkpoint_quantum(sqlite3 *, const char *, unsigned int,
                                  sqlite3_oskt_quantum_stats *);

/* Test-only callback is thread-local and inert when NULL. It is never an
 * automatic process killer. The external crash driver owns the callback. */
int sqlite3_oskt_quantum_fault_hook(void (*)(const char *, void *), void *);
#endif
