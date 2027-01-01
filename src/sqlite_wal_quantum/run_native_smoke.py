"""Bounded private-process correctness test; does not admit performance runs."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
from modules.oskt_dissertation.common.st113_preflight import contained_output, available_memory


def run(binary, output, *, pmem_wal=None):
    binary, root = contained_output(binary), contained_output(output)
    root.mkdir(parents=True, exist_ok=False)
    if available_memory() < 128 * 1024**3:
        raise RuntimeError('HOST_MEMORY_RESERVE')
    with open('/run/lock/osk-ars-r7-runtime.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        from modules.oskt_dissertation.common.research_admission import snapshot,require_fixed_platform
        admission=snapshot()
        (root/'ADMISSION.json').write_text(json.dumps(admission,indent=2))
        require_fixed_platform(admission)
        if pmem_wal is not None:
            from ..splitmedia_vfs import _resolved_private
            pmem_wal=_resolved_private(pmem_wal,'pmem')
            if pmem_wal.exists() or not pmem_wal.parent.is_dir():raise ValueError('FRESH_WAL_EXISTING_PRIVATE_PARENT_REQUIRED')
        cg = Path('/sys/fs/cgroup/oskt_4rp_qsmoke_' + str(os.getpid()))
        cg.mkdir()
        (cg / 'memory.max').write_text(str(512 * 1024**2))
        (cg / 'memory.high').write_text(str(384 * 1024**2))
        def isolate():
            os.sched_setaffinity(0, set(range(26)))
            (cg / 'cgroup.procs').write_text(str(os.getpid()))
        command = [str(binary), str(root / 'smoke.db')]
        if pmem_wal is not None:command.append(str(pmem_wal))
        error, code, out, err = None, None, b'', b''
        try:
            child = subprocess.run(command, preexec_fn=isolate, capture_output=True, timeout=60)
            code, out, err = child.returncode, child.stdout, child.stderr
        except Exception as exc:
            error = repr(exc)
        finally:
            memory_events = (cg / 'memory.events').read_text()
            cg.rmdir()
        (root / 'stdout').write_bytes(out)
        (root / 'stderr').write_bytes(err)
        clwb=[]
        if pmem_wal is not None and code==0:
            try:
                events=[json.loads(line) for line in out.decode().splitlines()]
                clwb=[r for r in events if r.get('event')=='clwb_sync' and r.get('flushed_lines',0)>0 and r.get('native_sync_rc')==0]
                if not clwb or events[-1].get('status')!='PASS':raise ValueError('ACTUAL_CLWB_AND_QUANTUM_SMOKE_REQUIRED')
            except Exception as exc:error=repr(exc)
        result = {'status': 'PASS' if code == 0 and error is None else 'FAILED',
                  'returncode': code, 'error': error, 'argv': command,
                  'binary_sha256': hashlib.sha256(binary.read_bytes()).hexdigest(),
                  'stdout_sha256': hashlib.sha256(out).hexdigest(),
                  'memory_events': memory_events, 'cgroup_removed': not cg.exists(),
                  'crash_gate': 'NOT_RUN', 'performance_admitted': False}
        result.update(split_media=pmem_wal is not None,pmem_wal=str(pmem_wal) if pmem_wal else None,
                      observed_clwb_sync_events=len(clwb))
        (root / 'RESULT.json').write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result, indent=2))
        return 0 if result['status'] == 'PASS' else 1


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--binary', required=True)
    p.add_argument('--output', required=True)
    p.add_argument('--pmem-wal')
    a = p.parse_args()
    raise SystemExit(run(a.binary, a.output,pmem_wal=a.pmem_wal))
