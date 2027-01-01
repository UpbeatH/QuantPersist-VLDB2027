"""Read-only independent hash and ACK conservation check of raw crash evidence."""
import argparse
import hashlib
import json
from pathlib import Path


def digest(path):
    return hashlib.file_digest(path.open('rb'), 'sha256').hexdigest()


def check(root):
    terminal = json.loads((root/'CRASH_CONSISTENCY_RECEIPT.json').read_text())
    errors = []
    points = {}
    for entry in terminal['receipts']:
        folder = root/entry['case_id']
        receipt = folder/'CRASH_CASE_RECEIPT.json'
        if digest(receipt) != entry['sha256']:
            errors.append([entry['case_id'], 'CASE_HASH'])
        row = json.loads(receipt.read_text())
        for name, expected in row['artifact_sha256'].items():
            if digest(folder/name) != expected:
                errors.append([entry['case_id'], name])
        fixture = json.loads((folder/'FIXTURE_RECEIPT.json').read_text())
        verifier = json.loads((folder/'STOCK_VERIFIER_RECEIPT.json').read_text())
        acks = {r['txid']: (r['rows'], r['checksum']) for r in fixture['events'] if r.get('event')=='ack'}
        verified = {r['txid']: (r['rows'], r['checksum']) for r in verifier['events'] if r.get('event')=='verified_transaction'}
        summaries = [r for r in verifier['events'] if r.get('event')=='verification_summary']
        faults = [r for r in fixture['events'] if r.get('event')=='fault_reached']
        if (not acks or any(verified.get(k)!=v for k,v in acks.items()) or
                fixture['returncode']!=-9 or verifier['returncode']!=0 or
                len(faults)!=1 or faults[0]['fault_point']!=row['fault_point'] or
                len(summaries)!=1 or summaries[0].get('integrity_check')!='ok' or
                summaries[0].get('partial_transactions')!=0):
            errors.append([entry['case_id'], 'RAW_RECOVERY_PREDICATE'])
        points[row['fault_point']] = points.get(row['fault_point'],0)+1
    if len(terminal['receipts'])!=400 or len(points)!=5 or set(points.values())!={80}:
        errors.append(['CAMPAIGN','DENOMINATOR'])
    return {'status':'PASS' if not errors else 'FAILED', 'cases':len(terminal['receipts']),
            'fault_point_counts':points, 'mismatches':len(errors), 'errors':errors,
            'terminal_sha256':digest(root/'CRASH_CONSISTENCY_RECEIPT.json')}


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('root',type=Path)
    args=parser.parse_args()
    result=check(args.root)
    print(json.dumps(result,indent=2))
    raise SystemExit(result['mismatches']!=0)
