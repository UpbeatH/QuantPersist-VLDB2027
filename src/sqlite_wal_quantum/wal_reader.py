"""Read-only SQLite WAL parser with native rolling checksum verification.

File-format evidence can verify committed prefixes but cannot infer the active
reader-safe frontier or authorize backfill. It never modifies WAL/SHM/DB files.
"""
from dataclasses import dataclass
import struct
from .prefix_model import Frame, PrefixError


def checksum(data: bytes, state=(0, 0), *, byteorder='little'):
    if byteorder not in ('little', 'big') or len(data) % 8:
        raise PrefixError('WAL_CHECKSUM_INPUT_INVALID')
    words = struct.unpack(('<' if byteorder == 'little' else '>') +
                          str(len(data) // 4) + 'I', data)
    s0, s1 = state
    for i in range(0, len(words), 2):
        s0 = (s0 + words[i] + s1) & 0xffffffff
        s1 = (s1 + words[i + 1] + s0) & 0xffffffff
    return s0, s1


@dataclass(frozen=True)
class ParsedWal:
    page_size: int
    salt: tuple[int, int]
    checkpoint_sequence: int
    frames: tuple[Frame, ...]
    committed_frames: tuple[Frame, ...]
    mx_frame: int
    suffix_status: str
    suffix_bytes: int
    checksum_byteorder: str


def parse_wal(raw: bytes) -> ParsedWal:
    if len(raw) < 32:
        raise PrefixError('WAL_HEADER_TRUNCATED')
    magic, version, page_size, sequence, salt1, salt2, c0, c1 = struct.unpack('>8I', raw[:32])
    if magic not in (0x377f0682, 0x377f0683):
        raise PrefixError('WAL_MAGIC_INVALID')
    if version != 3007000:
        raise PrefixError('WAL_VERSION_UNSUPPORTED')
    if page_size < 512 or page_size > 65536 or page_size & (page_size - 1):
        raise PrefixError('WAL_PAGE_SIZE_INVALID')
    order = 'little' if magic == 0x377f0682 else 'big'
    state = checksum(raw[:24], byteorder=order)
    if state != (c0, c1):
        raise PrefixError('WAL_HEADER_CHECKSUM_INVALID')
    salt = salt1, salt2
    frame_size, offset, maximum = page_size + 24, 32, 0
    frames = []
    status = 'COMPLETE'
    while offset < len(raw):
        if len(raw) - offset < frame_size:
            status = 'TRUNCATED_FRAME_SUFFIX'
            break
        chunk = raw[offset:offset + frame_size]
        page, database_pages, a, b, f0, f1 = struct.unpack('>6I', chunk[:24])
        if (a, b) != salt:
            status = 'STALE_GENERATION_SUFFIX'
            break
        if page == 0:
            status = 'INVALID_PAGE_SUFFIX'
            break
        next_state = checksum(chunk[:8] + chunk[24:], state, byteorder=order)
        if next_state != (f0, f1):
            status = 'CHECKSUM_INVALID_SUFFIX'
            break
        state = next_state
        frames.append(Frame(len(frames) + 1, page, salt, database_pages, chunk[24:]))
        if database_pages:
            maximum = len(frames)
        offset += frame_size
    if status == 'COMPLETE' and len(frames) > maximum:
        status = 'VALID_UNCOMMITTED_SUFFIX'
    return ParsedWal(page_size, salt, sequence, tuple(frames), tuple(frames[:maximum]),
                     maximum, status, len(raw) - (32 + maximum * frame_size), order)
