/* OSKT_QUANTUM_API_BEGIN */
SQLITE_API int sqlite3_wal_checkpoint_quantum(
  sqlite3 *db, const char *schema, unsigned int quantum,
  sqlite3_oskt_quantum_stats *stats
){
  OsktQuantumContext context;
  int rc, nLog=-1, nCkpt=-1;
  if( !stats ) return SQLITE_MISUSE;
  memset(stats,0,sizeof(*stats));
  if( !db || !schema || !schema[0] || osktQuantumContext ){
    stats->rc=SQLITE_MISUSE; return SQLITE_MISUSE;
  }
  if( quantum==0 ){
    stats->native_path=1;
    rc=sqlite3_wal_checkpoint_v2(db,schema,SQLITE_CHECKPOINT_PASSIVE,&nLog,&nCkpt);
    stats->rc=rc;
    return rc;
  }
  if( quantum>1024 ){ stats->rc=SQLITE_RANGE; return SQLITE_RANGE; }
  context.db=db; context.quantum=quantum; context.stats=stats;
  osktQuantumContext=&context;
  rc=sqlite3_wal_checkpoint_v2(db,schema,SQLITE_CHECKPOINT_PASSIVE,&nLog,&nCkpt);
  osktQuantumContext=0;
  stats->rc=rc;
  return rc;
}
/* OSKT_QUANTUM_API_END */
