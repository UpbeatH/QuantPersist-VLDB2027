"""Default-disabled external 400-case SIGKILL and unmodified recovery gate.

This source is generated offline. Native invocation belongs to the authorized
parent executor. Every output and binary stays in the private remote workspace.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import random
import re
import selectors
import shutil
import signal
import socket
import subprocess
import time

from .build_quantum_source import PINNED_SOURCE_ID, PINNED_SQLITE_C_SHA256, transform_amalgamation
from .crash_gate import FAULT_POINTS, evaluate_crash_gate, make_crash_plan

WORKSPACE = Path('/mnt/nvme1/oskt_4rp_workspace')
PINNED_HEADER_SHA256 = '19585c8b5230e9d4f223bf31b709ece7b6a0bb3faf00d8310625d8e58cda1b1d'
LINUX_SIGKILL = 9  # Stable Linux wait-status ABI; pure audits also run on Windows.


def sha_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def private(path):
    candidate = Path(path).resolve()
    if candidate == WORKSPACE or not candidate.is_relative_to(WORKSPACE):
        raise ValueError('PRIVATE_REMOTE_WORKSPACE_CHILD_REQUIRED')
    return candidate


def write_json(path, value):
    with Path(path).open('x') as stream:
        json.dump(value, stream, sort_keys=True, indent=2)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())


def validate_physical_wal_name(name):
    if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}',name):
        raise ValueError('PRIVATE_WAL_BASENAME_REQUIRED')
    return name


def prospective_cases(seed=2026112703):
    rows = []
    for case in make_crash_plan(seed):
        rng = random.Random(case.seed)
        rows.append(asdict(case) | {'quantum': rng.choice((64, 128, 256, 512, 1024)),
                                   'presteps': rng.randrange(3), 'maximum_fixture_seconds': 120})
    return rows


def audit_case(case, fixture_events, verifier_events, *, fixture_exit_code,
               checker_exit_code, patch_sha256, checker_sha256, fixture_pid,
               timed_out=False):
    """Pure arithmetic/checks over actual received records; unit fixtures are mocks."""
    failures = []
    ack_rows = [row for row in fixture_events if row.get('event') == 'ack']
    acknowledgements = {}
    for row in ack_rows:
        txid = row.get('txid')
        if (type(txid) is not int or txid <= 0 or txid in acknowledgements or
                type(row.get('rows')) is not int or not 2 <= row['rows'] <= 8 or
                not re.fullmatch('[0-9a-f]{16}', str(row.get('checksum')))):
            failures.append('INVALID_OR_DUPLICATE_ACK')
        else:
            acknowledgements[txid] = row
    if not acknowledgements or sorted(acknowledgements) != list(range(1, len(acknowledgements) + 1)):
        failures.append('ACK_PREFIX_EMPTY_OR_NOT_CONTIGUOUS')
    initialized = [r for r in fixture_events if r.get('event') == 'initialized']
    pinned = [r for r in fixture_events if r.get('event') == 'reader_pinned']
    snapshots = [r for r in fixture_events if r.get('event') == 'reader_snapshot_verified']
    released = [r for r in fixture_events if r.get('event') == 'reader_released']
    if (len(initialized) != 1 or initialized[0].get('init_wal_truncated') is not True or
            initialized[0].get('seed') != case['seed'] or
            initialized[0].get('sqlite_version') != '3.51.3' or
            initialized[0].get('source_id') != PINNED_SOURCE_ID):
        failures.append('INITIALIZATION_OR_SOURCE_IDENTITY_INVALID')
    if (len(pinned) != 1 or pinned[0].get('snapshot_transactions') != 0 or
            len(snapshots) != 1 or snapshots[0].get('before') != 0 or snapshots[0].get('after') != 0 or
            len(released) != 1 or released[0].get('acknowledged_transactions') != len(acknowledgements)):
        failures.append('READER_PIN_OR_RELEASE_NOT_VERIFIED')
    reached = [r for r in fixture_events if r.get('event') == 'fault_reached']
    fault_ok = (len(reached) == 1 and reached[0].get('fault_point') == case['fault_point'] and
                reached[0].get('self_pid') == fixture_pid and fixture_exit_code == -LINUX_SIGKILL and not timed_out)
    if not fault_ok:
        failures.append('REQUIRED_SELF_SIGKILL_NOT_OBSERVED')
    if all(len(rows) == 1 for rows in (initialized, pinned, snapshots, released, reached)) and ack_rows:
        positions = [fixture_events.index(initialized[0]), fixture_events.index(pinned[0]),
                     fixture_events.index(ack_rows[0]), fixture_events.index(ack_rows[-1]),
                     fixture_events.index(snapshots[0]), fixture_events.index(released[0]),
                     fixture_events.index(reached[0])]
        if positions != sorted(positions) or len(set(positions)) != (6 if len(ack_rows) == 1 else 7):
            failures.append('READER_ACK_FAULT_EVENT_ORDER_INVALID')
    if len(reached) == 1:
        hit = reached[0]
        if case['fault_point'] == 'generation_reuse':
            drained = [r for r in fixture_events if r.get('event') == 'quantum_drain_complete']
            if (hit.get('native_reset') is not True or len(drained) != 1 or
                    not 0 < drained[0].get('t', 0) == drained[0].get('s', -1) or
                    drained[0].get('acknowledged_transactions') != len(acknowledgements)):
                failures.append('NATIVE_GENERATION_REUSE_BOUNDARY_NOT_CONFIRMED')
        else:
            if not 0 <= hit.get('f', -1) < hit.get('t', -1) <= hit.get('s', -1):
                failures.append('INVALID_NATIVE_PREFIX_AT_FAULT')
            if case['fault_point'] == 'after_partial_page_write' and not (
                    hit.get('pages_written') == 1 and hit.get('page_versions', 0) >= 2):
                failures.append('FAULT_NOT_STRICTLY_PARTIAL_PAGE_WRITE')
    summaries = [r for r in verifier_events if r.get('event') == 'verification_summary']
    summary = summaries[0] if len(summaries) == 1 else {}
    if (checker_exit_code != 0 or summary.get('status') != 'PASS' or summary.get('rc') != 0 or
            summary.get('integrity_check') != 'ok' or summary.get('partial_transactions') != 0 or
            summary.get('sqlite_version') != '3.51.3' or summary.get('source_id') != PINNED_SOURCE_ID):
        failures.append('UNMODIFIED_RECOVERY_CHECK_FAILED')
    verified = {}
    for row in verifier_events:
        if row.get('event') != 'verified_transaction':
            continue
        txid = row.get('txid')
        if type(txid) is not int or txid in verified or row.get('complete') is not True:
            failures.append('INCOMPLETE_OR_DUPLICATE_RECOVERED_TRANSACTION')
        else:
            verified[txid] = row
    if summary.get('transaction_count') != len(verified):
        failures.append('RECOVERED_TRANSACTION_DENOMINATOR_MISMATCH')
    lost = sorted(set(acknowledgements) - set(verified))
    mismatched = [tx for tx in acknowledgements.keys() & verified.keys()
                  if any(acknowledgements[tx].get(k) != verified[tx].get(k) for k in ('rows', 'checksum'))]
    if lost or mismatched:
        failures.append('ACK_TRANSACTION_MISSING_OR_CHANGED')
    # An unacknowledged transaction may exist only as a complete transaction;
    # the stock verifier checks every transaction, not merely the ACK subset.
    return {'case_id': case['case_id'], 'fault_point': case['fault_point'], 'seed': case['seed'],
            'status': 'PASS' if not failures else 'FAILED', 'failures': failures,
            'source_variant': 'quantum_patch', 'patch_sha256': patch_sha256,
            'checker_sha256': checker_sha256, 'checker_unmodified': True,
            'fault_reached': fault_ok and not any('FAULT' in x or 'GENERATION' in x for x in failures),
            'termination_signal': 'SIGKILL' if fixture_exit_code == -LINUX_SIGKILL else None,
            'fixture_exit_code': fixture_exit_code, 'checker_exit_code': checker_exit_code,
            'integrity_check': summary.get('integrity_check'),
            'acknowledged_transactions': len(acknowledgements),
            'acknowledged_transactions_lost': len(lost) + len(mismatched),
            'lost_ack_ids': lost, 'changed_ack_ids': mismatched,
            'partial_transactions': summary.get('partial_transactions'),
            'unacknowledged_complete_transactions': sorted(set(verified) - set(acknowledgements)),
            'observed_quantum_pages_written': sum(int(r.get('pages_written', 0)) for r in fixture_events
                if r.get('event') in ('quantum_step_complete', 'fault_reached')),
            'writer_wal_bytes_before_checkpoint': next((r.get('wal_bytes') for r in fixture_events
                if r.get('event') == 'writer_done'), None),
            'device_bytes_written': None,
            'device_write_cost_scope': 'NOT_INSTRUMENTED_BY_THIS_DRIVER',
            'quantum': case['quantum'], 'presteps': case['presteps']}


def memory_available():
    for line in Path('/proc/meminfo').read_text().splitlines():
        if line.startswith('MemAvailable:'):
            return int(line.split()[1]) * 1024
    raise RuntimeError('MEMAVAILABLE_UNKNOWN')


def capture_process(command, directory, name, cgroup, timeout):
    directory = Path(directory)
    events, parse_errors, buffer = [], [], b''
    started = time.monotonic()
    def isolate():
        os.sched_setaffinity(0, set(range(26)))
        (cgroup / 'cgroup.procs').write_text(str(os.getpid()))
    with (directory / (name + '.stderr')).open('xb') as err, \
            (directory / (name + '.stdout')).open('xb') as out, \
            (directory / (name + '.received_acks.jsonl')).open('x') as acks:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=err, preexec_fn=isolate, start_new_session=True, bufsize=0)
        selector = selectors.DefaultSelector()
        selector.register(process.stdout, selectors.EVENT_READ)
        timed_out = False
        try:
            while selector.get_map():
                if time.monotonic() - started > timeout or memory_available() < 128 * 1024**3:
                    timed_out = True
                    if process.poll() is None:
                        os.killpg(process.pid, signal.SIGKILL)
                for key, _ in selector.select(timeout=.25):
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    out.write(chunk)
                    out.flush()
                    buffer += chunk
                    while b'\n' in buffer:
                        line, buffer = buffer.split(b'\n', 1)
                        try:
                            row = json.loads(line)
                            if not isinstance(row, dict):
                                raise ValueError('OBJECT_REQUIRED')
                            events.append(row)
                            if row.get('event') == 'ack':
                                acks.write(json.dumps({'received_monotonic_ns': time.monotonic_ns(), 'ack': row}) + '\n')
                                acks.flush()
                        except (ValueError, UnicodeError) as exc:
                            parse_errors.append(repr(exc))
            if buffer:
                parse_errors.append('UNTERMINATED_STDOUT_RECORD')
            process.wait(timeout=10)
        finally:
            selector.close()
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            process.stdout.close()
            out.flush(); os.fsync(out.fileno())
            acks.flush(); os.fsync(acks.fileno())
    return {'argv': command, 'pid': process.pid, 'returncode': process.returncode,
            'events': events, 'parse_errors': parse_errors, 'timed_out': timed_out,
            'elapsed_seconds': time.monotonic() - started}


def build_binaries(root, stock_source, patched_source, header_dir, *, split_media=False):
    folder = Path(__file__).parent
    if sha_file(stock_source) != PINNED_SQLITE_C_SHA256:
        raise ValueError('UNMODIFIED_PINNED_SQLITE_SOURCE_REQUIRED')
    if sha_file(header_dir / 'sqlite3.h') != PINNED_HEADER_SHA256:
        raise ValueError('UNMODIFIED_PINNED_SQLITE_HEADER_REQUIRED')
    expected = transform_amalgamation(stock_source.read_bytes())
    if hashlib.sha256(expected).hexdigest() != sha_file(patched_source):
        raise ValueError('PATCHED_SOURCE_DOES_NOT_MATCH_CURRENT_PINNED_TRANSFORM')
    outputs = {}
    split_folder=folder.parent
    for label, sqlite_source, driver in [
            ('fixture', patched_source, folder / 'fault_fixture.c'),
            ('stock_verifier', stock_source, folder / 'stock_recovery_verifier.c')]:
        original_driver=driver
        extras=[]
        if split_media:
            driver=split_folder/('splitmedia_fault_fixture.c' if label=='fixture' else 'splitmedia_stock_verifier.c')
            extras=[str(split_folder/'splitmedia_redirect_vfs.c'),str(split_folder/'pmem_wal_mapping.c')]
        binary = root / label
        command = ['gcc', '-std=c11', '-O2', '-pthread', '-DSQLITE_THREADSAFE=1',
                   '-DSQLITE_ENABLE_API_ARMOR=1', '-I' + str(header_dir), '-I' + str(folder),
                   str(sqlite_source), str(driver), *extras, '-ldl', '-lm', '-o', str(binary)]
        result = subprocess.run(command, capture_output=True, timeout=180)
        (root / (label + '.compile.stdout')).write_bytes(result.stdout)
        (root / (label + '.compile.stderr')).write_bytes(result.stderr)
        row = {'argv': command, 'returncode': result.returncode,
               'sqlite_source_sha256': sha_file(sqlite_source),
               'driver_source_sha256': sha_file(driver),
               'binary_sha256': sha_file(binary) if binary.exists() else None}
        outputs[label] = row
        if split_media:
            row['sqlite_algorithm_unmodified']=label=='stock_verifier'
            row['vfs']='oskt_split_clwb' if label=='fixture' else 'oskt_split_fdatasync'
            row['original_driver_sha256']=sha_file(original_driver)
            row['splitmedia_source_sha256']={name:sha_file(split_folder/name) for name in (
                'splitmedia_redirect_vfs.c','splitmedia_clwb_io.c.inc','pmem_wal_mapping.c',
                'pmem_wal_mapping.h','splitmedia_fixture_binding.h')}
        if result.returncode:
            write_json(root / 'BUILD_FAILED.json', outputs)
            raise RuntimeError('NATIVE_DRIVER_BUILD_FAILED:' + label)
    write_json(root / 'BUILD_RECEIPT.json', outputs)
    return outputs


def preserve_preimage(case_root, database, *, wal_path=None):
    directory = case_root / 'before_stock_recovery'
    directory.mkdir()
    files = []
    for suffix in ('', '-wal', '-shm'):
        source = Path(str(database) + suffix)
        if suffix=='-wal' and wal_path is not None:source=Path(wal_path)
        if not source.exists():
            files.append({'suffix': suffix, 'present': False})
            continue
        destination = directory / (database.name+suffix)
        with source.open('rb') as src, destination.open('xb') as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)
            dst.flush(); os.fsync(dst.fileno())
        files.append({'suffix': suffix, 'source_path':str(source),'present': True, 'bytes': destination.stat().st_size,
                      'sha256': sha_file(destination)})
    write_json(directory / 'MANIFEST.json', files)
    return files


def run(output, stock_source, patched_source, header_dir, *, enable_fault_injection=False,
        plan_seed=2026112703, continue_after_failure=False, selected_case_ids=None,pmem_root=None,physical_wal_name="database.sqlite-wal"):
    if not enable_fault_injection:
        raise PermissionError('FAULT_INJECTION_DEFAULT_DISABLED')
    if os.name != 'posix' or os.geteuid() != 0:
        raise PermissionError('AUTHORIZED_REMOTE_LINUX_ROOT_EXECUTOR_REQUIRED')
    if socket.gethostname() != 'b514' or os.uname().release != '7.0.14-oskt-ftraceon':
        raise PermissionError('FIXED_ST113_KERNEL_REQUIRED')
    if not set(os.sched_getaffinity(0)) <= set(range(26, 36)):
        raise PermissionError('CONTROL_CPU_AFFINITY_26_TO_35_REQUIRED')
    root, stock_source, patched_source, header_dir = map(private, (output, stock_source, patched_source, header_dir))
    if pmem_root is not None:
        from ..splitmedia_vfs import _resolved_private
        pmem_root=_resolved_private(pmem_root,'pmem')
    physical_wal_name=validate_physical_wal_name(physical_wal_name)
    cases = prospective_cases(plan_seed)
    if selected_case_ids and (len(set(selected_case_ids)) != len(selected_case_ids) or
            not set(selected_case_ids) <= {case['case_id'] for case in cases}):
        raise ValueError('UNKNOWN_OR_DUPLICATE_SELECTED_CRASH_CASE')
    root.mkdir(parents=True, exist_ok=False)
    write_json(root / 'PLAN.json', {'schema_version': 1, 'role': 'process_crash_correctness_only',
        'planned': 400, 'cases': cases, 'selected_case_ids': selected_case_ids,
        'selected_subset_is_not_full_gate': bool(selected_case_ids), 'planned_host_reboots': 0,
        'pmem_root':str(pmem_root) if pmem_root else None,'split_media':pmem_root is not None,
        'physical_wal_name':physical_wal_name})
    import fcntl
    lock = open('/run/lock/osk-ars-r7-runtime.lock', 'a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        write_json(root / 'CRASH_CONSISTENCY_RECEIPT.json', {
            'status': 'NOT_ADMITTED', 'execution_status': 'STOPPED_SHARED_LOCK',
            'planned': 400, 'valid': 0, 'failed': 0, 'not_run': 400,
            'failure': repr(exc), 'performance_native_runs': 0})
        lock.close()
        return 1
    receipts = []
    try:
        from modules.oskt_dissertation.common.research_admission import snapshot,require_fixed_platform
        admission=snapshot();write_json(root/'ADMISSION.json',admission);require_fixed_platform(admission)
        if memory_available() < 128 * 1024**3:
            raise RuntimeError('HOST_MEMORY_RESERVE')
        if shutil.disk_usage(root).free < 32 * 1024**3:
            raise RuntimeError('PRIVATE_WORKSPACE_STORAGE_RESERVE')
        if pmem_root is not None:
            from modules.oskt_dissertation.common.st113_preflight import statx_dax
            pmem_root.mkdir(parents=True,exist_ok=False)
            probe=pmem_root/'DAX_PROBE'
            with probe.open('xb') as stream:stream.write(b'oskt split WAL qualification\n');stream.flush();os.fsync(stream.fileno())
            dax=statx_dax(str(probe))
            write_json(root/'PMEM_DAX_RECEIPT.json',{'path':str(probe),'statx':dax,'probe_sha256':sha_file(probe)})
            if dax.get('dax_enabled') is not True:raise RuntimeError('PMEM_DAX_REQUIRED')
        builds = build_binaries(root, stock_source, patched_source, header_dir,split_media=pmem_root is not None)
        checker_sha = builds['stock_verifier']['binary_sha256']
        patch_sha = sha_file(patched_source)
        for case in cases:
            if selected_case_ids and case['case_id'] not in selected_case_ids:
                continue
            directory = root / case['case_id']
            directory.mkdir()
            write_json(directory / 'CASE.json', case)
            database = directory / 'database.sqlite'
            wal_path=None
            if pmem_root is not None:
                media_directory=pmem_root/case['case_id'];media_directory.mkdir()
                wal_path=media_directory/physical_wal_name
            cg = Path('/sys/fs/cgroup/oskt_4rp_rp3_crash_' + str(os.getpid()))
            cg.mkdir()
            (cg / 'memory.max').write_text(str(256 * 1024**2))
            (cg / 'memory.high').write_text(str(192 * 1024**2))
            row = {'case_id': case['case_id'], 'fault_point': case['fault_point'], 'seed': case['seed'],
                   'source_variant': 'quantum_patch', 'patch_sha256': patch_sha,
                   'checker_sha256': checker_sha, 'checker_unmodified': True,
                   'fault_reached': False, 'termination_signal': None, 'integrity_check': None,
                   'acknowledged_transactions_lost': None, 'partial_transactions': None,
                   'checker_exit_code': None, 'status': 'FAILED'}
            try:
                fixture = capture_process([str(root / 'fixture'), str(database), str(case['seed']),
                    case['fault_point'], str(case['presteps']), str(case['quantum']), '--enable-self-sigkill']+
                    ([str(wal_path)] if wal_path else []),
                    directory, 'fixture', cg, case['maximum_fixture_seconds'])
                write_json(directory / 'FIXTURE_RECEIPT.json', fixture)
                preimage = preserve_preimage(directory, database,wal_path=wal_path)
                if wal_path is not None:
                    if Path(str(database)+'-wal').exists() or not wal_path.is_file():raise RuntimeError('SPLIT_WAL_PLACEMENT_REQUIRED')
                    write_json(directory/'MEDIA_BEFORE_RECOVERY.json',{'database':str(database),'wal':str(wal_path),
                        'wal_statx':statx_dax(str(wal_path)),'wal_device':wal_path.stat().st_dev,
                        'wal_inode':wal_path.stat().st_ino,'wal_sha256':sha_file(wal_path)})
                checker = capture_process([str(root / 'stock_verifier'), str(database), str(case['seed'])]+
                    ([str(wal_path)] if wal_path else []),
                    directory, 'stock_verifier', cg, 120)
                write_json(directory / 'STOCK_VERIFIER_RECEIPT.json', checker)
                row = audit_case(case, fixture['events'], checker['events'],
                    fixture_exit_code=fixture['returncode'], checker_exit_code=checker['returncode'],
                    patch_sha256=patch_sha, checker_sha256=checker_sha, fixture_pid=fixture['pid'],
                    timed_out=fixture['timed_out'] or checker['timed_out'])
                if fixture['parse_errors'] or checker['parse_errors']:
                    row['status'] = 'FAILED'
                    row['failures'].append('MALFORMED_PROCESS_STDOUT')
                    row['fault_reached'] = False
                row['preimage'] = preimage
                if wal_path is not None:
                    row.update(sqlite_checker_algorithm_unmodified=True,checker_vfs_modified=True,
                        checker_vfs='oskt_split_fdatasync',fixture_vfs='oskt_split_clwb',pmem_wal=str(wal_path))
            except Exception as exc:
                row['failure'] = repr(exc)
            finally:
                try:
                    cg.rmdir()
                    row['cgroup_removed'] = True
                except OSError as exc:
                    row['cgroup_removed'] = False
                    row['cleanup_failure'] = repr(exc)
            artifact_names = ['CASE.json', 'fixture.stdout', 'fixture.stderr', 'fixture.received_acks.jsonl',
                              'FIXTURE_RECEIPT.json', 'stock_verifier.stdout', 'stock_verifier.stderr',
                              'stock_verifier.received_acks.jsonl', 'STOCK_VERIFIER_RECEIPT.json',
                              'before_stock_recovery/MANIFEST.json']
            if wal_path is not None:artifact_names.append('MEDIA_BEFORE_RECOVERY.json')
            row['artifact_sha256'] = {name: sha_file(directory / name) for name in artifact_names
                                      if (directory / name).is_file()}
            write_json(directory / 'CRASH_CASE_RECEIPT.json', row)
            receipts.append(row)
            print(json.dumps({'case_id': case['case_id'], 'status': row['status'],
                              'completed_cases': len(receipts), 'planned': 400}), flush=True)
            if row['status'] != 'PASS' and not continue_after_failure:
                break
        result = evaluate_crash_gate(make_crash_plan(plan_seed), receipts,
            expected_patch_sha256=patch_sha, expected_checker_sha256=checker_sha)
        result['raw_recovery_predicate_counts'] = {k: result[k] for k in ('valid', 'failed', 'not_run')}
        result['valid'] = sum(row['status'] == 'PASS' for row in receipts)
        result['failed'] = len(receipts) - result['valid']
        result['not_run'] = 400 - len(receipts)
        result['status'] = 'PASS' if result['valid'] == 400 else 'NOT_ADMITTED'
        result['environment_restored'] = all(row.get('cgroup_removed') for row in receipts)
        result['case_statuses_all_pass'] = all(row['status'] == 'PASS' for row in receipts)
        if not result['environment_restored'] or not result['case_statuses_all_pass']:
            result['status'] = 'NOT_ADMITTED'
        result.update({'role': 'process_crash_correctness_only', 'power_loss_claim': False,
            'stock_source_sha256': PINNED_SQLITE_C_SHA256, 'patched_source_sha256': patch_sha,
            'stock_checker_binary_sha256': checker_sha, 'performance_native_runs': 0,
            'fixture_binary_sha256': builds['fixture']['binary_sha256'],
            'split_media':pmem_root is not None,'checker_vfs_modified':pmem_root is not None,
            'plan_sha256': sha_file(root / 'PLAN.json'),
            'build_receipt_sha256': sha_file(root / 'BUILD_RECEIPT.json'),
            'receipts': [{'case_id': row['case_id'],
                          'sha256': sha_file(root / row['case_id'] / 'CRASH_CASE_RECEIPT.json')}
                         for row in receipts]})
        write_json(root / 'CRASH_CONSISTENCY_RECEIPT.json', result)
        print(json.dumps(result, sort_keys=True), flush=True)
        return 0 if result['status'] == 'PASS' else 1
    except Exception as exc:
        write_json(root / 'CRASH_CONSISTENCY_RECEIPT.json', {
            'status': 'NOT_ADMITTED', 'execution_status': 'FAILED_ENGINEERING',
            'planned': 400, 'valid': sum(r.get('status') == 'PASS' for r in receipts),
            'failed': sum(r.get('status') != 'PASS' for r in receipts),
            'not_run': 400-len(receipts), 'failure': repr(exc),
            'performance_native_runs': 0})
        return 1
    finally:
        lock.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True)
    parser.add_argument('--stock-source', required=True, type=Path)
    parser.add_argument('--patched-source', required=True, type=Path)
    parser.add_argument('--header-dir', required=True, type=Path)
    parser.add_argument('--enable-fault-injection', action='store_true')
    parser.add_argument('--plan-seed', type=int, default=2026112703)
    parser.add_argument('--continue-after-failure', action='store_true')
    parser.add_argument('--case-id', action='append')
    parser.add_argument('--pmem-root')
    parser.add_argument('--physical-wal-name',default='database.sqlite-wal')
    args = parser.parse_args()
    raise SystemExit(run(args.output, args.stock_source, args.patched_source, args.header_dir,
        enable_fault_injection=args.enable_fault_injection, plan_seed=args.plan_seed,
        continue_after_failure=args.continue_after_failure, selected_case_ids=args.case_id,pmem_root=args.pmem_root,physical_wal_name=args.physical_wal_name))
