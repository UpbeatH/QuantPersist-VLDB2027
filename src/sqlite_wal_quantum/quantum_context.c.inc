/* OSKT_QUANTUM_CONTEXT_BEGIN: inserted only into pinned SQLite 3.51.3. */
typedef struct sqlite3_oskt_quantum_stats {
  unsigned int f, s, t;
  unsigned int attempted_before, attempted_after;
  unsigned int salt[2];
  unsigned int scanned_headers, page_versions, pages_written;
  unsigned int oversized_txn, native_path, entered;
  unsigned int durable_frame, wal_sync_skipped;
  int outcome, rc;
} sqlite3_oskt_quantum_stats;
typedef struct OsktQuantumContext {
  sqlite3 *db;
  u32 quantum;
  sqlite3_oskt_quantum_stats *stats;
} OsktQuantumContext;
static _Thread_local OsktQuantumContext *osktQuantumContext;
static _Thread_local void (*osktQuantumFault)(const char *, void *);
static _Thread_local void *osktQuantumFaultArgument;
static void osktQuantumFaultPoint(const char *site){
  if( osktQuantumFault ) osktQuantumFault(site, osktQuantumFaultArgument);
}
SQLITE_API int sqlite3_oskt_quantum_fault_hook(
  void (*callback)(const char *, void *), void *argument
){
  if( osktQuantumContext ) return SQLITE_MISUSE;
  osktQuantumFault = callback;
  osktQuantumFaultArgument = argument;
  return SQLITE_OK;
}
/* OSKT_QUANTUM_CONTEXT_END */
