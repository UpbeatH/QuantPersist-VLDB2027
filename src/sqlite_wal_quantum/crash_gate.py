"""Plan/account for native crash tests; this module does not execute them."""
from dataclasses import dataclass
import random

FAULT_POINTS = ('after_wal_sync', 'after_partial_page_write',
                'before_nbackfill_publish', 'after_nbackfill_publish', 'generation_reuse')


@dataclass(frozen=True)
class CrashCase:
    case_id: str
    fault_point: str
    seed: int


def make_crash_plan(seed=2026112703):
    randomizer = random.Random(seed)
    points = list(FAULT_POINTS) * 80
    randomizer.shuffle(points)
    return tuple(CrashCase('crash-%04d' % i, point, randomizer.randrange(2**31))
                 for i, point in enumerate(points))


def evaluate_crash_gate(plan, receipts, *, expected_patch_sha256,
                        expected_checker_sha256):
    """Account for actual patched-primitive receipts, never stock substitutes.

    The caller independently verifies binary/source hashes against artifacts.
    Passing this receipt gate is necessary, not a proof of physical power loss.
    """
    plan = tuple(plan)
    planned = {case.case_id: case for case in plan}
    if len(planned) != 400 or len(plan) != 400:
        raise ValueError('EXACT_400_UNIQUE_CRASH_CASES_REQUIRED')
    seen, passed, failed = set(), [], []
    if not expected_patch_sha256 or not expected_checker_sha256:
        raise ValueError('SOURCE_AND_CHECKER_IDENTITIES_REQUIRED')
    for row in receipts:
        case_id = row.get('case_id')
        if case_id not in planned or case_id in seen:
            raise ValueError('UNKNOWN_OR_DUPLICATE_CRASH_CASE')
        seen.add(case_id)
        case = planned[case_id]
        valid = (row.get('fault_point') == case.fault_point and row.get('seed') == case.seed
                 and row.get('source_variant') == 'quantum_patch'
                 and row.get('patch_sha256') == expected_patch_sha256
                 and row.get('checker_sha256') == expected_checker_sha256
                 and row.get('checker_unmodified') is True
                 and row.get('fault_reached') is True
                 and row.get('termination_signal') == 'SIGKILL'
                 and row.get('integrity_check') == 'ok'
                 and row.get('acknowledged_transactions_lost') == 0
                 and row.get('partial_transactions') == 0
                 and row.get('checker_exit_code') == 0)
        (passed if valid else failed).append(case_id)
    missing = sorted(planned.keys() - seen)
    return {'status': 'PASS' if len(passed) == 400 else 'NOT_ADMITTED',
            'planned': 400, 'valid': len(passed), 'failed': len(failed), 'not_run': len(missing),
            'failed_case_ids': failed, 'not_run_case_ids': missing,
            'performance_admitted': len(passed) == 400,
            'physical_power_loss_tested': False}
