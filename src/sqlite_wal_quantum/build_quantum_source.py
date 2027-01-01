"""Fixed-input transformation for the private SQLite 3.51.3 quantum primitive.

Large upstream source stays outside Git in the authorized remote workspace.
This script never compiles or executes a database program. The output remains
unqualified until actual native invariants/crash tests pass.
"""
import argparse
import hashlib
import json
from pathlib import Path

PINNED_SQLITE_C_SHA256 = '9512509b1bccb7461f79bea8aad6280ae4699e925fa4804381b71f59e7efb0c5'
PINNED_SQLITE_C_SHA3_256 = '32d5424f97e0a7fc5ed2f6335afbb58be4e0298bd7117a34e39d345ff13d859e'
PINNED_SOURCE_ID = '2026-03-13 10:38:09 737ae4a34738ffa0c3ff7f9bb18df914dd1cad163f28fd6b6e114a344fe6d618'


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('PINNED_SOURCE_ANCHOR_COUNT:' + str(text.count(old)) + ':' + old[:80])
    return text.replace(old, new, 1)


def transform_amalgamation(raw: bytes) -> bytes:
    if (hashlib.sha256(raw).hexdigest() != PINNED_SQLITE_C_SHA256 or
            hashlib.sha3_256(raw).hexdigest() != PINNED_SQLITE_C_SHA3_256):
        raise ValueError('EXACT_SQLITE_3510300_SOURCE_REQUIRED')
    text = raw.decode('utf-8')
    if PINNED_SOURCE_ID not in text:
        raise ValueError('SQLITE_SOURCE_ID_MISMATCH')
    folder = Path(__file__).parent
    context = (folder / 'quantum_context.c.inc').read_text() + (folder / 'quantum_durable.c.inc').read_text()
    backfill = (folder / 'quantum_backfill.c.inc').read_text()
    api = (folder / 'quantum_api.c.inc').read_text()
    text = replace_once(text, 'static void walRestartHdr(Wal *pWal, u32 salt1){',
                        context + '\nstatic void walRestartHdr(Wal *pWal, u32 salt1){')
    reset_start = text.index('static void walRestartHdr(Wal *pWal, u32 salt1){')
    reset_end = text.index('\n}\n', reset_start) + 3
    reset = text[reset_start:reset_end]
    reset = replace_once(reset, '  assert( pInfo->aReadMark[0]==0 );',
                         '  assert( pInfo->aReadMark[0]==0 );\n'
                         '  osktQuantumFaultPoint("generation_reuse");')
    text = text[:reset_start] + reset + text[reset_end:]
    checkpoint_start = text.index('static int walCheckpoint(')
    checkpoint_end = text.index('\n}\n', checkpoint_start) + 3
    checkpoint = text[checkpoint_start:checkpoint_end]
    checkpoint = replace_once(checkpoint, '  szPage = walPagesize(pWal);',
        '  if( osktQuantumContext && (osktQuantumContext->db!=db ||\n'
        '      eMode!=SQLITE_CHECKPOINT_PASSIVE) ) return SQLITE_MISUSE;\n'
        '  szPage = walPagesize(pWal);')
    checkpoint = replace_once(checkpoint, '    if( pInfo->nBackfill<mxSafeFrame ){',
        '    if( pInfo->nBackfill<mxSafeFrame && !osktQuantumContext ){')
    checkpoint = replace_once(checkpoint, '    if( pIter\n',
        '    if( (pIter || (osktQuantumContext && pInfo->nBackfill<mxSafeFrame))\n')
    checkpoint = replace_once(checkpoint, '      if( 0==bChg ){',
        '      if( 0==bChg ){\n'
        '        if( osktQuantumContext ){\n'
        '          rc=osktQuantumBackfill(pWal,db,pInfo,mxSafeFrame,sync_flags,zBuf);\n'
        '        }else{')
    checkpoint = replace_once(checkpoint,
        '      }\n\n      /* Release the reader lock held while backfilling */',
        '        }\n      }else if( osktQuantumContext ){\n'
        '        osktQuantumContext->stats->outcome=4;\n'
        '        rc=SQLITE_ABORT;\n'
        '      }\n\n      /* Release the reader lock held while backfilling */')
    text = text[:checkpoint_start] + backfill + '\n' + checkpoint + text[checkpoint_end:]
    frames_start=text.index('static int walFrames(')
    frames_end=text.index('\n}\n',frames_start)+3
    frames=text[frames_start:frames_end]
    frames=replace_once(frames,'  int nExtra = 0;', '  u32 osktDurableCommit = 0;\n  int nExtra = 0;')
    frames=replace_once(frames,'  if( isCommit && WAL_SYNC_FLAGS(sync_flags)!=0 ){',
        '  if( isCommit && WAL_SYNC_FLAGS(sync_flags)!=0 ){\n'
        '    osktDurableCommit=iFrame; /* Before unsynced tail padding. */')
    frames=replace_once(frames,'      pWal->iCallback = iFrame;',
        '      pWal->iCallback = iFrame;\n'
        '      if( osktDurableCommit ) osktQuantumRememberDurable(pWal,osktDurableCommit);')
    text=text[:frames_start]+frames+text[frames_end:]
    # A partial quantum never enters the native FULL/RESTART/TRUNCATE branch;
    # the public wrapper always requests PASSIVE, while quantum=0 is unchanged.
    text += '\n#ifndef SQLITE_OMIT_WAL\n' + api + '\n#endif\n'
    return ('#if defined(SQLITE_OMIT_WAL)\n#error OSKT_QUANTUM_REQUIRES_WAL\n#endif\n' + text).encode()


def build(source, output):
    workspace = Path('/mnt/nvme1/oskt_4rp_workspace')
    source, output = Path(source).resolve(), Path(output).resolve()
    if not source.is_relative_to(workspace) or not output.is_relative_to(workspace) or output == workspace:
        raise ValueError('REMOTE_PRIVATE_NVME_WORKSPACE_REQUIRED')
    original = source.read_bytes()
    patched = transform_amalgamation(original)
    output.mkdir(parents=True, exist_ok=False)
    patched_path = output / 'sqlite3_quantum.c'
    patched_path.write_bytes(patched)
    fragments = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                 for path in Path(__file__).parent.glob('quantum_*.c.inc')}
    receipt = {'status': 'SOURCE_TRANSFORMED_NATIVE_UNQUALIFIED',
               'source_path': str(source), 'patched_path': str(patched_path),
               'source_sha256': hashlib.sha256(original).hexdigest(),
               'patched_sha256': hashlib.sha256(patched).hexdigest(),
               'source_sha3_256': hashlib.sha3_256(original).hexdigest(),
               'source_id': PINNED_SOURCE_ID, 'fragments_sha256': fragments,
               'native_compilation': 'NOT_RUN', 'crash_gate': 'NOT_RUN',
               'performance_admitted': False}
    (output / 'SOURCE_TRANSFORM_RECEIPT.json').write_text(json.dumps(receipt, indent=2) + '\n')
    print(json.dumps(receipt, indent=2))


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--source', required=True)
    p.add_argument('--output', required=True)
    a = p.parse_args()
    build(a.source, a.output)
