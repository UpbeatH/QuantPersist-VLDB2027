#pragma once
#include "sqlite3.h"
#include <stdint.h>
typedef struct {
  uint64_t start,end,scan,rw,sync,pages,syncs,asyncs,lock_ns;
  int log,done,rc,oversized,attempted,before,limit;
} Measure;
int qp_step(sqlite3*, int, Measure*);
void qp_reset(void);
void qp_last(Measure*);
