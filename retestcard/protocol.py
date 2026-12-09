"""Wire formats and shared validation for the shared retest card.

RT01 source volume (42 bytes)::

    offset  size  field
    0       4     magic b"RT01"
    4       32    16 little-endian i16 originals, sample points 0..15
    36      2     little-endian u16 retest mask; the low ten bits map to
                  zero-based sample points 0..9, bits 10..15 must be zero
    38      4     little-endian CRC32 over bytes 0..37

RT02 shared frame (60 bytes)::

    offset  size  field
    0       4     magic b"RT02"
    4       2     lane 0 little-endian u16 reserved bitmap, bits 0..11
    6       2     lane 1 little-endian u16 reserved bitmap, bits 0..11
    8       48    16 groups of little-endian i16 original + u8 status cell
    56      4     little-endian CRC32 over bytes 0..55

Each station keeps exactly twelve reserved bitmap cells (bits 0..11);
bits 12..15 must be zero.  Public status-cell encoding: 0 = no trial
send (void), 1 = one trial send (once), 2 = two trial sends (twice).  A
point's cell equals the number of lane bitmaps whose reserved cell for
that point is set, so the bitmaps faithfully record the trial sends and
cells of points that were actually sent are 1 or 2.

A receiver may additionally clear any one reserved cell or status cell
of points 0..11 and rewrite the frame; every rewrite must recompute the
CRC.  ``parse_frame`` tolerates exactly one such cleared cell, expressed
as a single status cell inside 0..11 sitting one away from its bitmap
population count; any further deviation, or a deviation outside 0..11,
is an invalid erase range and is rejected.
"""

import struct
import zlib

RT01_MAGIC = b"RT01"
RT02_MAGIC = b"RT02"

SAMPLE_COUNT = 16
LANE_COUNT = 2
LANE_IDS = (0, 1)

MASK_BITS = 10                  # mask bits map to zero-based points 0..9
MASK_MAX = (1 << MASK_BITS) - 1

CELL_BITS = 12                  # each station keeps twelve reserved cells
CELL_MAX = (1 << CELL_BITS) - 1

STATUS_VOID = 0                 # no trial send
STATUS_ONCE = 1                 # one trial send
STATUS_TWICE = 2                # two trial sends
STATUS_MAX = STATUS_TWICE

#: Public status-cell encoding.
STATUS_ENCODING = {
    STATUS_VOID: "void",
    STATUS_ONCE: "once",
    STATUS_TWICE: "twice",
}

SAMPLE_MIN = -32768
SAMPLE_MAX = 32767
SAMPLE_RANGE = SAMPLE_MAX - SAMPLE_MIN  # 65535

CHUNK_MAX = 64                  # largest accepted non-empty chunk, in bytes
VOLUME_SIZE = 42
FRAME_SIZE = 60
VOLUME_BODY = VOLUME_SIZE - 4
FRAME_BODY = FRAME_SIZE - 4


def crc32(data):
    """CRC32 of ``data`` as an unsigned 32-bit integer."""
    return zlib.crc32(bytes(data)) & 0xFFFFFFFF


def encode_status(sent):
    """Public status-cell value for a number of trial sends (0..2)."""
    if isinstance(sent, bool) or not isinstance(sent, int):
        raise ValueError("trial sends must be 0, 1 or 2")
    if sent < STATUS_VOID or sent > STATUS_MAX:
        raise ValueError("trial sends must be 0, 1 or 2")
    return sent


def decode_status(cell):
    """Number of trial sends encoded by a public status cell."""
    if isinstance(cell, bool) or cell not in STATUS_ENCODING:
        raise ValueError("unknown status cell")
    return cell


def status_name(cell):
    """Public name of a status-cell value."""
    return STATUS_ENCODING[decode_status(cell)]


def check_lane(lane):
    """Return the lane id when it is 0 or 1, otherwise raise ``ValueError``."""
    if isinstance(lane, bool) or not isinstance(lane, int):
        raise ValueError("lane must be 0 or 1")
    if lane < 0 or lane >= LANE_COUNT:
        raise ValueError("lane must be 0 or 1")
    return lane


def check_samples(samples):
    """True when ``samples`` is 16 plain ints inside the i16 range."""
    if not isinstance(samples, (tuple, list)) or len(samples) != SAMPLE_COUNT:
        return False
    for value in samples:
        if isinstance(value, bool) or not isinstance(value, int):
            return False
        if value < SAMPLE_MIN or value > SAMPLE_MAX:
            return False
    return True


def check_mask(mask):
    """True iff only the low ten mask bits are set."""
    return (
        isinstance(mask, int)
        and not isinstance(mask, bool)
        and 0 <= mask <= MASK_MAX
    )


def check_bitmaps(bitmaps):
    """True iff both lane bitmaps fit their twelve reserved cells."""
    if not isinstance(bitmaps, (tuple, list)) or len(bitmaps) != LANE_COUNT:
        return False
    for bitmap in bitmaps:
        if isinstance(bitmap, bool) or not isinstance(bitmap, int):
            return False
        if bitmap < 0 or bitmap > CELL_MAX:
            return False
    return True


def check_cells(cells):
    """True iff all sixteen cells use the public 0/1/2 encoding."""
    if not isinstance(cells, (tuple, list)) or len(cells) != SAMPLE_COUNT:
        return False
    for cell in cells:
        if isinstance(cell, bool) or not isinstance(cell, int):
            return False
        if cell < STATUS_VOID or cell > STATUS_MAX:
            return False
    return True


def bit_of(bitmaps, lane, index):
    """The reserved cell of lane ``lane``'s bitmap for point ``index``."""
    return (bitmaps[lane] >> index) & 1


def cell_from_bitmaps(bitmaps, index):
    """Trial-send count for one point, from both lane bitmaps."""
    return bit_of(bitmaps, 0, index) + bit_of(bitmaps, 1, index)


def cells_from_bitmaps(bitmaps):
    """All sixteen public status cells implied by both lane bitmaps."""
    return tuple(cell_from_bitmaps(bitmaps, index) for index in range(SAMPLE_COUNT))


def bitmaps_from_mask(mask):
    """Both lanes trial-send exactly the samples the mask selects.

    Both stations read the same volume and carry no per-lane choice, so
    each lane's reserved bitmap holds the mask bits for points 0..9;
    reserved points 10..11 stay clear.
    """
    if not check_mask(mask):
        raise ValueError("mask must use only the low ten bits")
    return (mask, mask)


def selection_mask(bitmaps):
    """The retest selection recorded by a frame: the union of both bitmaps."""
    return (bitmaps[0] | bitmaps[1]) & MASK_MAX


def recovered_mask(bitmaps, cells):
    """The selection recovered from a frame, tolerating one erased cell.

    A point is selected when either bitmap reserves it or its status
    cell still records a trial send.  This recovers a point whose
    reserved cell a receiver cleared, and never reaches beyond the low
    ten mask bits.
    """
    mask = 0
    for index in range(MASK_BITS):
        if bit_of(bitmaps, 0, index) or bit_of(bitmaps, 1, index) or cells[index]:
            mask |= 1 << index
    return mask


def check_cell_record(bitmaps, cells):
    """True when ``cells`` record the trial sends of ``bitmaps``.

    A clean frame has every status cell equal to the number of lane
    reserved cells set for that point.  A receiver may additionally
    clear one reserved cell of points 0..11 while leaving the status
    cells intact, so that single cell then sits one above its bitmap
    population count.  Exactly one deviation of +1 inside cells 0..11 is
    the only allowed erase trace; a second deviation, a lowered cell,
    or a deviation outside the twelve reserved cells means the erase
    range does not match and is rejected.
    """
    deviations = []
    for index in range(SAMPLE_COUNT):
        delta = cells[index] - cell_from_bitmaps(bitmaps, index)
        if delta:
            deviations.append((index, delta))
    if not deviations:
        return True
    if len(deviations) != 1:
        return False
    index, delta = deviations[0]
    return index < CELL_BITS and delta == 1


def pack_volume(samples, mask):
    """Build a 42-byte RT01 volume; the CRC covers the first 38 bytes."""
    if not check_samples(samples):
        raise ValueError("samples must be 16 integers in [-32768, 32767]")
    if not check_mask(mask):
        raise ValueError("mask must use only the low ten bits")
    body = RT01_MAGIC + struct.pack("<16h", *samples) + struct.pack("<H", mask)
    return body + struct.pack("<I", crc32(body))


def parse_volume(data):
    """Strictly parse one RT01 volume.

    Returns ``(samples, mask)``.  Returns ``None`` for a bad magic, a
    length other than 42 (truncated or trailing bytes), illegal mask
    bits, or a CRC error.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return None
    data = bytes(data)
    if len(data) != VOLUME_SIZE or data[:4] != RT01_MAGIC:
        return None
    if crc32(data[:VOLUME_BODY]) != struct.unpack_from("<I", data, VOLUME_BODY)[0]:
        return None
    mask = struct.unpack_from("<H", data, 4 + SAMPLE_COUNT * 2)[0]
    if not check_mask(mask):
        return None
    return struct.unpack_from("<16h", data, 4), mask


def pack_frame(samples, bitmaps, cells):
    """Build a 60-byte RT02 frame, always recomputing its CRC.

    Fields must be in range; this builder does not require the cells to
    agree with the bitmaps, so a caller may construct an erased or
    otherwise rewritten frame deliberately.
    """
    if not check_samples(samples):
        raise ValueError("samples must be 16 integers in [-32768, 32767]")
    if not check_bitmaps(bitmaps):
        raise ValueError("lane bitmaps must fit twelve reserved cells")
    if not check_cells(cells):
        raise ValueError("cells must use the 0/1/2 public encoding")
    body = bytearray(RT02_MAGIC)
    body += struct.pack("<HH", bitmaps[0], bitmaps[1])
    for index in range(SAMPLE_COUNT):
        body += struct.pack("<hB", samples[index], cells[index])
    body += struct.pack("<I", crc32(body))
    return bytes(body)


def parse_frame(data):
    """Strictly parse one RT02 frame.

    Returns ``(samples, bitmaps, cells)``.  Returns ``None`` for a bad
    magic, a length other than 60, a CRC error, a reserved bitmap
    outside its twelve cells, an illegal status cell, cells that do not
    record the trial sends, or an erase outside the single allowed cell
    of points 0..11.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return None
    data = bytes(data)
    if len(data) != FRAME_SIZE or data[:4] != RT02_MAGIC:
        return None
    if crc32(data[:FRAME_BODY]) != struct.unpack_from("<I", data, FRAME_BODY)[0]:
        return None
    bitmaps = struct.unpack_from("<HH", data, 4)
    if not check_bitmaps(bitmaps):
        return None
    samples = tuple(
        struct.unpack_from("<h", data, 8 + 3 * index)[0]
        for index in range(SAMPLE_COUNT)
    )
    cells = tuple(data[8 + 3 * index + 2] for index in range(SAMPLE_COUNT))
    if not check_cells(cells):
        return None
    if not check_cell_record(bitmaps, cells):
        return None
    return samples, bitmaps, cells
