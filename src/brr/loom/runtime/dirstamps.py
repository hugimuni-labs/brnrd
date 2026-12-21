"""Bulk directory metadata on Darwin, with a portable stat fallback.

APFS can return file identity, size and timestamps in batches. The checkpoint
reader calls this under its normal folder lock. Unchanged batches reuse the
decoded metadata. Links, incomplete attributes and syscall errors use the
portable path so both readers see the same effective files.
"""
from __future__ import annotations

from bisect import bisect_right
import os
import struct
import sys
from functools import lru_cache

# XNU getattrlistbulk(2) with common NAME, OBJTYPE, MODTIME, CHGTIME, FILEID
# and file TOTALSIZE. Returned attributes precede the requested fixed fields.
_COMMON = 0x82000C09
_FILE_SIZE = 2
_HEADER = struct.Struct("=6IiII")
_FILE = struct.Struct("=qqqqQq")
_BUFFER_SIZE = 256 * 1024
_REGULAR, _DIRECTORY, _SYMLINK = 1, 2, 5


@lru_cache(maxsize=1)
def _binding():
    if sys.platform != "darwin" or struct.calcsize("P") != 8:
        return None
    import ctypes

    try:
        read = ctypes.CDLL(None, use_errno=True).getattrlistbulk
    except AttributeError:
        return None
    read.argtypes = (ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                     ctypes.c_size_t, ctypes.c_uint64)
    read.restype = ctypes.c_int
    return ctypes, read


def _decode_page(page, count, device, at=0):
    stamps, offsets, names = {}, [], []
    for _ in range(count):
        size, common, _, _, file, _, offset, length, kind = _HEADER.unpack_from(page, at)
        if common & 0x80000009 != 0x80000009:
            raise ValueError("incomplete directory record")
        start = at + 24 + offset
        if not (size >= 36 and length and at + 36 <= start < start + length <= at + size <= len(page)):
            raise ValueError("invalid bulk directory record")
        name = os.fsdecode(page[start:start + length - 1])
        if kind == _SYMLINK:
            raise ValueError("bulk metadata cannot follow links")
        if kind == _REGULAR:
            if size < _HEADER.size + _FILE.size or common != _COMMON or file != _FILE_SIZE:
                raise ValueError("incomplete file metadata")
            mtime, m_ns, ctime, c_ns, inode, fsize = _FILE.unpack_from(page, at + _HEADER.size)
            stamps[name] = (device, inode, fsize, mtime * 10**9 + m_ns, ctime * 10**9 + c_ns)
        elif kind != _DIRECTORY or name.endswith(".gen"):
            raise ValueError("unsupported bulk directory entry")
        offsets.append(at)
        names.append(name)
        at += size
    return stamps, offsets, names, at


def _common_prefix(left, right):
    low, high = 0, len(left)
    while low < high:
        middle = (low + high + 1) // 2
        if left[:middle] == right[:middle]:
            low = middle
        else:
            high = middle - 1
    return low


def _page(raw, count, device, previous=None):
    if previous is not None:
        key, stamps, offsets, names = previous
        old_device, old_count, old_raw = key
        if (device, count) == (old_device, old_count):
            same_size = raw[:len(old_raw)]
            if same_size == old_raw:
                return previous
            # This catches the common case of overwriting one record's time
            # or size fields. A layout change goes to the full decoder.
            first = bisect_right(offsets, _common_prefix(same_size, old_raw)) - 1
            added, _, updated, end = _decode_page(raw, 1, device, offsets[first])
            expected_end = offsets[first + 1] if first + 1 < count else len(old_raw)
            if (updated[0] == names[first] and end == expected_end
                    and same_size[end:] == old_raw[end:]):
                new_stamps = dict(stamps)
                new_stamps.pop(names[first], None)
                new_stamps.update(added)
                return (device, count, same_size), new_stamps, offsets, names
    stamps, offsets, names, end = _decode_page(raw, count, device)
    return (device, count, raw[:end]), stamps, offsets, names


def bulk_stamps(folder, previous):
    """Return decoded batch snapshots, or None when portable stat is required."""
    binding = _binding()
    if binding is None:
        return None
    ctypes, read = binding
    attrlist = ctypes.create_string_buffer(struct.pack("=HH5I", 5, 0, _COMMON, 0, 0, _FILE_SIZE, 0))
    buffer = ctypes.create_string_buffer(_BUFFER_SIZE)
    batches = []
    try:
        fd = os.open(folder, os.O_RDONLY)
        try:
            device = os.fstat(fd).st_dev
            while (count := read(fd, attrlist, buffer, _BUFFER_SIZE, 0)) > 0:
                idx = len(batches)
                prior = previous[idx] if idx < len(previous) else None
                batches.append(_page(buffer.raw, count, device, prior))
            if count < 0:
                return None
        finally:
            os.close(fd)
    except (OSError, ValueError, struct.error):
        return None
    if len(batches) == len(previous) and all(a is b for a, b in zip(batches, previous)):
        return previous
    return tuple(batches)
