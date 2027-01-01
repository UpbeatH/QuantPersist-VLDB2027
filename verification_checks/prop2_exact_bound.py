#!/usr/bin/env python3
"""Exact step bound for Algorithm 1: K <= 2*floor(D/(Q+1))+1."""
import math,random
def steps(tx,Q):
    ends=[sum(tx[:i+1]) for i in range(len(tx))]; F=i=k=0
    while i<len(ends):
        fit=[j for j in range(i,len(ends)) if ends[j]<=F+Q]
        j=fit[-1] if fit else i            # no commit fits: take the next one whole
        F=ends[j]; i=j+1; k+=1
    return k
random.seed(1); paper=exact=equal=0; n=100000
for _ in range(n):
    Q=random.choice([1,2,3,4,8,16,64])
    tx=[random.choice([1,Q,Q+1,max(1,Q//2),random.randint(1,2*Q)]) for _ in range(random.randint(1,12))]
    D=sum(tx); k=steps(tx,Q)
    paper+=k>2*math.ceil(D/Q)+sum(t>Q for t in tx); exact+=k>2*(D//(Q+1))+1; equal+=k==2*(D//(Q+1))+1
print(f'{n} logs: paper bound violated {paper}, exact bound violated {exact}, equality reached {equal}')
for Q in (4,64,256): assert steps([1,Q]*10+[1],Q)==21==2*((10*(Q+1)+1)//(Q+1))+1
