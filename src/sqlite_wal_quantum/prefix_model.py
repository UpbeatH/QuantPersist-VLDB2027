"""Executable transaction-prefix specification; never writes a database file.

The native implementation must obtain safe_frame under SQLite's locks. A WAL
file length is never used as a substitute for that reader-constrained frontier.
"""
from dataclasses import dataclass
from enum import Enum
from typing import Iterable

Salt = tuple[int, int]


class PrefixError(ValueError):
    pass


class Outcome(str, Enum):
    READY = 'READY'
    OVERSIZED_TXN = 'OVERSIZED_TXN'
    BLOCKED_NO_PROGRESS = 'BLOCKED_NO_PROGRESS'
    NATIVE_RECOVERY_REQUIRED = 'NATIVE_RECOVERY_REQUIRED'


@dataclass(frozen=True)
class Frame:
    index: int
    page: int
    salt: Salt
    database_pages: int = 0  # Nonzero only on a transaction's commit frame.
    payload: bytes = b''


@dataclass(frozen=True)
class Frontier:
    salt: Salt
    backfill: int
    attempted: int
    safe_frame: int
    mx_frame: int


@dataclass(frozen=True)
class PrefixPlan:
    outcome: Outcome
    frontier: Frontier
    target: int
    database_pages: int | None
    page_versions: tuple[Frame, ...]
    quantum: int
    native_reuse_allowed: bool = False


def _natural(value, name, *, positive=False):
    if type(value) is not int or value < (1 if positive else 0):
        raise PrefixError(name + '_MUST_BE_INTEGER')


def choose_prefix(frontier: Frontier, frames: Iterable[Frame], quantum: int) -> PrefixPlan:
    """Choose a complete committed prefix and each page's last version in it.

    Refuse an outstanding failed-attempt interval instead of lowering attempted.
    This conservative model requires native recovery before further partial work.
    """
    _natural(quantum, 'QUANTUM', positive=True)
    for name in ('backfill', 'attempted', 'safe_frame', 'mx_frame'):
        _natural(getattr(frontier, name), name.upper())
    f, attempted, safe, maximum = (frontier.backfill, frontier.attempted,
                                    frontier.safe_frame, frontier.mx_frame)
    if not (f <= attempted <= maximum and f <= safe <= maximum):
        raise PrefixError('FRONTIER_ORDER_INVALID')
    if len(frontier.salt) != 2 or any(type(x) is not int or not 0 <= x <= 0xffffffff
                                    for x in frontier.salt):
        raise PrefixError('SALT_INVALID')
    rows = tuple(frames)
    if len(rows) < maximum:
        raise PrefixError('COMMITTED_FRAME_PREFIX_MISSING')
    rows = rows[:maximum]
    for expected, frame in enumerate(rows, 1):
        if frame.index != expected or type(frame.index) is not int:
            raise PrefixError('FRAME_PREFIX_NOT_CONTIGUOUS')
        _natural(frame.page, 'PAGE', positive=True)
        _natural(frame.database_pages, 'DATABASE_PAGES')
        if frame.salt != frontier.salt:
            raise PrefixError('WAL_GENERATION_MISMATCH')
    committed = {frame.index: frame for frame in rows if frame.database_pages}
    if maximum and maximum not in committed:
        raise PrefixError('MXFRAME_NOT_COMMIT_BOUNDARY')
    if f and f not in committed:
        raise PrefixError('BACKFILL_NOT_COMMIT_BOUNDARY')
    if attempted > f:
        return PrefixPlan(Outcome.NATIVE_RECOVERY_REQUIRED, frontier, f, None, (), quantum)
    endpoints = [n for n in committed if f < n <= safe]
    if not endpoints:
        return PrefixPlan(Outcome.BLOCKED_NO_PROGRESS, frontier, f, None, (), quantum)
    within = [n for n in endpoints if n <= f + quantum]
    target = max(within) if within else min(endpoints)
    outcome = Outcome.READY if within else Outcome.OVERSIZED_TXN
    database_pages = committed[target].database_pages
    latest = {}
    for frame in rows[f:target]:
        if frame.page <= database_pages:
            latest[frame.page] = frame
    return PrefixPlan(outcome, frontier, target, database_pages,
                      tuple(latest[key] for key in sorted(latest)), quantum)


@dataclass
class PrefixExecution:
    """State-machine assertions for a future native implementation.

    Events are explicit observations supplied by tests/native instrumentation;
    this class does not issue sync, pwrite, lock, publish or WAL-reset operations.
    """
    plan: PrefixPlan
    salt: Salt
    attempted: int
    backfill: int
    wal_synced: bool = False
    failed: bool = False
    published: bool = False

    def __post_init__(self):
        self.written_pages = set()
        self._generation()
        if self.plan.outcome not in (Outcome.READY, Outcome.OVERSIZED_TXN):
            raise PrefixError('PLAN_NOT_EXECUTABLE')
        if (self.attempted != self.plan.frontier.attempted or
                self.backfill != self.plan.frontier.backfill):
            raise PrefixError('FRONTIER_CHANGED_BEFORE_EXECUTION')

    def _generation(self):
        if self.salt != self.plan.frontier.salt:
            raise PrefixError('WAL_GENERATION_MISMATCH')

    def observe_wal_sync(self, *, success: bool):
        self._generation()
        if self.published or self.written_pages:
            raise PrefixError('WAL_SYNC_ORDER_INVALID')
        self.failed |= not success
        self.wal_synced = success and not self.failed

    def begin_backfill(self):
        self._generation()
        if not self.wal_synced or self.failed or self.published:
            raise PrefixError('WAL_SYNC_REQUIRED')
        self.attempted = max(self.attempted, self.plan.target)

    def observe_page_write(self, page: int, *, success: bool):
        self._generation()
        if (not self.wal_synced or self.attempted != self.plan.target or
                self.failed or self.published):
            raise PrefixError('PAGE_WRITE_ORDER_INVALID')
        if page not in {frame.page for frame in self.plan.page_versions}:
            raise PrefixError('PAGE_OUTSIDE_TARGET_PREFIX')
        if page in self.written_pages:
            raise PrefixError('DUPLICATE_PAGE_WRITE')
        if not success:
            self.failed = True
            return
        self.written_pages.add(page)

    def publish_backfill(self, *, checkpoint_lock_held: bool):
        self._generation()
        expected = {frame.page for frame in self.plan.page_versions}
        if (not checkpoint_lock_held or not self.wal_synced or self.failed or self.published
                or self.attempted != self.plan.target or self.written_pages != expected):
            raise PrefixError('INCOMPLETE_OR_UNLOCKED_PREFIX_PUBLICATION')
        self.backfill = self.plan.target
        self.published = True

    def may_native_reset(self, *, current_salt: Salt, current_mx_frame: int,
                         database_synced: bool, no_wal_readers: bool) -> bool:
        """Necessary model conditions only; actual reset remains native SQLite."""
        return bool(self.published and not self.failed and current_salt == self.salt
                    and self.backfill == current_mx_frame and database_synced and no_wal_readers)
