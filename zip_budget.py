"""Pre-ZipFile resource budgets for single-disk ZIPs. ZiQi_Star.

Supports ordinary ZIPs, Python's force_zip64 local headers and fixed-size
ZIP64 end records. Split archives, prefixed archives with ZIP64 end records,
extensible ZIP64 end records and central directory signatures are outside this
format. No decompression occurs here.
"""
from contextlib import nullcontext
from pathlib import Path
import struct

_MIB = 1024 * 1024
_U16_MAX = 0xffff
_U32_MAX = 0xffffffff


def _zip64_extra(data, values):
    """Read ZIP64 values in the order of the sentinel fields they replace."""
    zip64 = None
    pos = 0
    while pos < len(data):
        if len(data) - pos < 4:
            raise ValueError("Malformed ZIP extra field")
        kind, length = struct.unpack_from("<HH", data, pos)
        pos += 4
        if length > len(data) - pos:
            raise ValueError("Malformed ZIP extra field length")
        if kind == 1:
            if zip64 is not None:
                raise ValueError("Duplicate ZIP64 extra field")
            zip64 = data[pos:pos + length]
        pos += length
    result = []
    pos = 0
    for value in values:
        if value == _U32_MAX:
            if zip64 is None or len(zip64) - pos < 8:
                raise ValueError("ZIP64 extra field omits a required value")
            value = struct.unpack_from("<Q", zip64, pos)[0]
            pos += 8
            if value >= _U32_MAX:
                raise ValueError("ZIP64 value exceeds package limits")
        result.append(value)
    return result


def preflight_zip(source, *, max_package=128 * _MIB, max_entries=2000,
                  max_uncompressed=128 * _MIB, max_central_directory=4 * _MIB):
    """Check bounded EOCD, directory and local headers before constructing ZipFile.

    Accepts a path or a caller-owned, seekable binary stream. Raises ValueError
    for a malformed/unsupported/over-budget archive, OSError
    for a filesystem failure. CRC, actual inflated length and member names are
    validated by the existing archive reader. The caller owns concurrent-write
    exclusion between this pass and use of the ZIP.
    """
    limits = (max_package, max_entries, max_uncompressed, max_central_directory)
    if any(type(value) is not int or value < 0 for value in limits):
        raise ValueError("ZIP budgets must be nonnegative integers")
    with (nullcontext(source) if hasattr(source, "read") else Path(source).open("rb")) as stream:
        size = stream.seek(0, 2)
        if size > max_package or size < 22:
            raise ValueError("ZIP package size exceeds budget or is truncated")
        def read_at(offset, count):
            if offset < 0 or count < 0 or offset + count > size:
                raise ValueError("ZIP structure is out of bounds")
            stream.seek(offset)
            data = stream.read(count)
            if len(data) != count:
                raise ValueError("ZIP changed or was truncated during preflight")
            return data
        tail_offset = max(0, size - (65535 + 22))
        tail = read_at(tail_offset, size - tail_offset)
        # Match Python's last-EOCD selection. A later signature in a comment is
        # rejected if ambiguous, rather than passing a different EOCD to ZipFile.
        pos = tail.rfind(b"PK\x05\x06")
        if pos < 0 or len(tail) - pos < 22:
            raise ValueError("Missing ZIP end-of-central-directory")
        fields = struct.unpack_from("<4s4H2IH", tail, pos)
        _, disk, cd_disk, disk_entries, count, cd_size, cd_offset, comment_size = fields
        eocd_offset = tail_offset + pos
        if pos + 22 + comment_size != len(tail):
            raise ValueError("ZIP EOCD comment/trailing data mismatch")
        directory_end = eocd_offset
        locator_offset = eocd_offset - 20
        if locator_offset >= 0 and read_at(locator_offset, 4) == b"PK\x06\x07":
            _, locator_disk, declared_record, disks = struct.unpack("<4sIQI", read_at(locator_offset, 20))
            directory_end = locator_offset - 56
            (sig, record_size, _, _, disk64, cd_disk64, disk_entries64, count64,
             cd_size64, cd_offset64) = struct.unpack("<4sQ2H2I4Q", read_at(directory_end, 56))
            if (sig != b"PK\x06\x06" or record_size != 44 or
                    declared_record != directory_end or declared_record != cd_offset64 + cd_size64):
                raise ValueError("Malformed, prefixed or extensible ZIP64 end record")
            if locator_disk or disks != 1 or disk64 or cd_disk64 or disk_entries64 != count64:
                raise ValueError("Multi-disk ZIP64 is not supported")
            legacy = (disk, cd_disk, disk_entries, count, cd_size, cd_offset)
            extended = (0, 0, disk_entries64, count64, cd_size64, cd_offset64)
            sentinels = (_U16_MAX,) * 4 + (_U32_MAX,) * 2
            if any(old != new and old != sentinel for old, new, sentinel in zip(legacy, extended, sentinels)):
                raise ValueError("ZIP64 end records disagree")
            disk, cd_disk, disk_entries, count, cd_size, cd_offset = extended
        elif count == _U16_MAX or _U32_MAX in (cd_size, cd_offset):
            raise ValueError("Missing ZIP64 locator")
        if disk or cd_disk or disk_entries != count:
            raise ValueError("Multi-disk ZIP is not supported")
        if count > max_entries or cd_size > max_central_directory:
            raise ValueError("ZIP directory budget exceeded")
        directory_start = directory_end - cd_size
        prefix = directory_start - cd_offset
        if cd_size < count * 46 or prefix < 0:
            raise ValueError("Invalid ZIP central-directory bounds")
        cursor, total = directory_start, 0
        regions = []
        for _ in range(count):
            if cursor + 46 > directory_end:
                raise ValueError("Truncated ZIP central header")
            header = read_at(cursor, 46)
            if header[:4] != b"PK\x01\x02":
                raise ValueError("Invalid ZIP central header signature")
            fields = struct.unpack("<4s6H3I5H2I", header)
            (_, made, needed, flags, method, mtime, mdate, crc, compressed,
             expanded, name_len, extra_len, comment_len, start_disk,
             internal, external, local_offset) = fields
            if start_disk:
                raise ValueError("Multi-disk ZIP member is not supported")
            end = cursor + 46 + name_len + extra_len + comment_len
            if end > directory_end:
                raise ValueError("ZIP central entry extends outside directory")
            name = read_at(cursor + 46, name_len)
            expanded, compressed, local_offset = _zip64_extra(
                read_at(cursor + 46 + name_len, extra_len), (expanded, compressed, local_offset))
            local_offset += prefix
            total += expanded
            if expanded > max_uncompressed or total > max_uncompressed or compressed > max_package:
                raise ValueError("ZIP expanded/compressed size budget exceeded")
            if local_offset + 30 > directory_start:
                raise ValueError("ZIP local header is outside data area")
            local = read_at(local_offset, 30)
            lf = struct.unpack("<4s5H3I2H", local)
            (sig, local_needed, local_flags, local_method, _, _, local_crc,
             local_compressed, local_expanded, local_name_len, local_extra_len) = lf
            if sig != b"PK\x03\x04" or flags != local_flags or method != local_method:
                raise ValueError("ZIP local/central header mismatch")
            data_offset = local_offset + 30 + local_name_len + local_extra_len
            if data_offset + compressed > directory_start:
                raise ValueError("ZIP member data is outside data area")
            if local_name_len != name_len or read_at(local_offset + 30, local_name_len) != name:
                raise ValueError("ZIP local/central filename mismatch")
            local_expanded, local_compressed = _zip64_extra(
                read_at(local_offset + 30 + local_name_len, local_extra_len), (local_expanded, local_compressed))
            if not flags & 8 and (local_crc, local_compressed, local_expanded) != (crc, compressed, expanded):
                raise ValueError("ZIP local/central size or CRC mismatch")
            regions.append((local_offset, data_offset + compressed))
            cursor = end
        if cursor != directory_end:
            raise ValueError("ZIP directory count/length mismatch")
        regions.sort()
        if any(right[0] < left[1] for left, right in zip(regions, regions[1:])):
            raise ValueError("Overlapping ZIP member data")
        if stream.seek(0, 2) != size:
            raise ValueError("ZIP changed during preflight")
