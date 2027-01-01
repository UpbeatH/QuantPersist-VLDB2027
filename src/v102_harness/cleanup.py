"""Run at the clean boundary after independent replay. Only v102 scratch is eligible."""
from pathlib import Path
import sys, os, json, hashlib, re, subprocess as sp, shutil
from environment import A, W, verify

SECOND=Path('/mnt/nvme1/oskt_v102_work')
PM=Path('/mnt/pmem1_dax/oskt_4rp')
LOCKS=[f'/var/tmp/oskt_v{i}_master_serial.lock' for i in (100,101,102)]

def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def read(p):return json.loads(p.read_bytes())
def seal(path,data):
    with path.open('x',encoding='utf8') as f:
        json.dump(data,f,indent=2);f.write('\n');f.flush();os.fsync(f.fileno())
def pristine():
    result=verify()
    assert result['status']=='PASS_READBACK',result['diff']
    state=result['observed']
    assert not [v for v in state['devices'].values() if 'oskt_v102' in v]
    assert not [v for v in state['mounts'] if 'oskt_v102' in v]
    assert not list(PM.glob('oskt_v102_*'))
    assert not list(Path('/sys/fs/cgroup').glob('system.slice/oskt-v102-*'))
    return result
def unoccupied(files,dirs):
    for task in Path('/proc').glob('[0-9]*'):
        if task.name==str(os.getpid()):continue
        for p in [task/'cwd',*(task/'fd').glob('*')]:
            try:target=Path(os.readlink(p))
            except (FileNotFoundError,ProcessLookupError):continue
            assert target not in files and target not in dirs,(target,task)
def file_id(p):
    st=p.lstat()
    assert p.resolve(strict=True)==p and p.is_file() and st.st_uid==0 and st.st_nlink==1
    return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns)
def locktest():
    return ['flock','-n','-F',LOCKS[0],'flock','-n','-F',LOCKS[1],'flock','-n','-F',LOCKS[2]]
def run(label):
    assert re.fullmatch('final[0-9]+',label)
    out=W/label
    final=read(out/'FINAL_REPLAY.json')
    assert final['status']=='PASS' and final['mismatches']==0
    for name,h in final['sha256'].items():assert digest(out/name)==h
    assert (out/'V102_FINAL_REPORT.md').is_file()
    assert not (A/'POST_CLEANUP.json').exists()
    initial=pristine()
    for root in (W,A,SECOND):
        assert root.resolve(strict=True)==root and root.is_dir() and not root.is_mount()
    assert len({p.stat().st_dev for p in (W,A,SECOND)})==3
    manifest=read(out/'ARCHIVES.json')
    for archive in manifest:
        p=Path(archive['file'])
        assert p.parent==A and p.resolve(strict=True)==p and p.stat().st_size==archive['bytes'] and digest(p)==archive['sha256']
    before=shutil.disk_usage(W).free
    # Only named failed-attempt copies, including any side files, are moved into
    # a separate recovery archive. Keep evidence independent of the raw index.
    copies={
        's5q1':'S5-qual-101-trace','s5q2':'S5-qual-101-trace',
        's5a':'S5-709-BOUND-4-fsync','smoke01':'smoke-101-smoke0'}
    folders=[W/run/name for run,name in copies.items()]
    for run in copies:assert read(A/(run+'.json'))['status']=='FAILED'
    template=W/'template_4194304.sqlite'
    files=[f for folder in folders for f in folder.iterdir()]
    assert all(f.name in ('db.sqlite','db.sqlite-shm','db.sqlite-wal') for f in files)
    assert all(folder/'db.sqlite' in files for folder in folders)
    assert any(t['stage']=='S6A' for t in final['stages'].values())
    entries={p:file_id(p) for p in [*files,template]}
    assert all(e[0]==W.stat().st_dev for e in entries.values())
    removable=[SECOND/x for x in ('block1/data','blockq1/data','block1','blockq1')]
    removable.extend(SECOND/('oskt_v102_'+n+'_'+d) for n,d in copies.items() if n.startswith('s5'))
    assert set(SECOND.rglob('*'))==set(removable)
    assert all(x.resolve(strict=True)==x and x.is_dir() and not x.is_mount() for x in removable)
    unoccupied(entries,[*folders,*removable,SECOND])
    assert shutil.disk_usage(A).free>sum(entries[p][2] for p in files)+(2<<30)
    aux=A/'auxiliary'
    aux.mkdir(mode=0o700,exist_ok=True)
    assert aux.resolve()==aux and aux.stat().st_dev==A.stat().st_dev
    dest=aux/(label+'-engineering.tar.zst')
    paths=sorted(p.relative_to(W).as_posix() for p in files)
    with dest.open('xb') as f:
        sp.run(['tar','--zstd','-cf','-','-C',W,'--',*paths],stdout=f,check=True)
        f.flush();os.fsync(f.fileno())
    assert sp.check_output(['tar','--zstd','-tf',dest],text=True).splitlines()==paths
    sp.run(['tar','--zstd','-df',dest,'-C',W],check=True)
    summary=dict(replay=label,replay_sha256=digest(out/'FINAL_REPLAY.json'),
                 initial=initial['status'],verified_archives=len(manifest),
                 engineering=dict(file=str(dest),sha256=digest(dest),bytes=dest.stat().st_size,
                                  members=paths,compared=True),
                 template=dict(file=str(template),sha256=digest(template),generator='formal.template(4194304)'),
                 released_bytes=sum(e[2] for e in entries.values()),free_before=before,
                 retained='private sources, build products, control logs and replay receipts')
    pristine()
    unoccupied(entries,[*folders,*removable,SECOND])
    for path,identity in entries.items():assert file_id(path)==identity
    seal(aux/(label+'-before.json'),summary)
    for path,identity in entries.items():
        assert file_id(path)==identity
        path.unlink()
    for p in [*folders,*removable,SECOND]:p.rmdir()
    assert not any(p.exists() for p in entries)
    summary.update(pristine(),free_after=shutil.disk_usage(W).free,removed_secondary=str(SECOND))
    seal(A/'POST_CLEANUP.json',summary)
    print(summary['status'],summary['verified_archives'],summary['released_bytes'])
def released():
    assert read(A/'POST_CLEANUP.json')['status']=='PASS_READBACK'
    sp.run(locktest()+['true'],check=True)
    x=pristine()
    x.update(exclusive_probes=LOCKS,post_cleanup_sha256=digest(A/'POST_CLEANUP.json'))
    seal(A/'LOCK_RELEASE.json',x)
    print(x['status'],x['post_cleanup_sha256'])
if __name__=='__main__':
    assert not sys.flags.optimize and os.getuid()==0
    assert not sp.check_output(['systemctl','list-units','oskt*','--state=active','--no-legend']).strip()
    if sys.argv[1]=='released':released()
    else:
        with open('/proc/locks') as f:records=f.read().splitlines()
        for lock in LOCKS:
            st=Path(lock).stat()
            assert any(rec.split()[1:5]==['FLOCK','ADVISORY','WRITE',str(os.getpid())] and
                       rec.split()[5].endswith(':'+str(st.st_ino)) for rec in records), lock
        run(sys.argv[1])
