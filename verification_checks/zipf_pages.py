#!/usr/bin/env python3
"""Pages written to the B-tree for one backlog: one pass against steps of Q frames."""
import numpy as np
rng=np.random.default_rng(7); ROWS=1048576            # one row per page, 3 rows per transaction
def keys(n,theta):
    if not theta: return rng.integers(0,ROWS,n)
    c=np.cumsum(1/np.arange(1,ROWS+1)**theta); return np.searchsorted(c/c[-1],rng.random(n))
for theta in (0,0.8,0.99):
    for rate,hold in ((200,10),(468,10),(468,60)):
        f=keys(3*rate*hold,theta); one=len(np.unique(f)); step=256//3*3
        q=sum(len(np.unique(f[i:i+step])) for i in range(0,len(f),step))
        print(f'theta={theta} {rate} tx/s {hold} s: one pass {one}, Q=256 {q} (+{100*(q/one-1):.1f}%)')
