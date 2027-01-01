"""Observe shared device state via sysfs without probing foreign mappings."""
from pathlib import Path
import json, platform, time, sys

W=Path('/var/tmp/oskt_v102r2_work')
A=Path('/mnt/pmem1_dax/oskt_v102r2_archives')
def read(p):
    return Path(p).read_text().strip()
def snapshot():
    out=dict(host=platform.node(),kernel=platform.release(),boot=read('/proc/sys/kernel/random/boot_id'),
             qos=read('/sys/fs/cgroup/io.cost.qos'),mounts=sorted(x for x in read('/proc/self/mounts').splitlines()
             if x.split()[1] in ('/','/mnt/nvme1','/mnt/pmem1_dax') or 'oskt_v102' in x),
             devices={},cpu={},controls={},residual=[])
    for p in Path('/sys/block').glob('*'):
        for k in ['dm/name','loop/backing_file']:
            if (p/k).is_file():
                try: out['devices'][p.name]=read(p/k)
                except FileNotFoundError: pass
    for i in (0,1):
        dev=Path(f'/sys/block/nvme{i}n1/queue')
        out['controls'][i]=[int(read(dev/f)) for f in ('read_ahead_kb','wbt_lat_usec')]
        out['devices'][f'nvme{i}']=read(f'/sys/class/nvme/nvme{i}/firmware_rev')
    for p in Path('/sys/devices/system/cpu/cpufreq').glob('policy*/scaling_governor'):
        out['cpu'][p.parent.name]=read(p)
    out['residual']=[str(p) for p in Path('/sys/fs/cgroup').glob('*v102*')]
    out['swap_limits']={str(p):read(p) for p in Path('/sys/fs/cgroup').glob('*.slice/memory.swap.max')}
    return json.loads(json.dumps(out))
def verify():
    x=snapshot()
    expected=json.loads((A/'baseline.json').read_text())
    diff=[k for k,v in expected.items() if x[k]!=v]
    if any(v!=[128,2000] for v in x['controls'].values()) or x['residual']:
        diff.append("controls_or_residual")
    return dict(status="DIFF" if diff else "PASS_READBACK",diff=diff,observed=x,utc_ns=time.time_ns())
if __name__=='__main__':
    if sys.argv[1]=='baseline':
        with (A/'baseline.json').open('x') as f: json.dump(snapshot(),f,indent=2)
    print(json.dumps(verify()))
