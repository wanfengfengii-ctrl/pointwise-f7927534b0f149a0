"""Gate and station functions for the shared retest card.

``issue`` drives the two old stations through the retest they used to
skip; ``read`` is what a station sees from the frame it actually
received; ``preview`` builds the frame a station trial-sends.
"""

from . import protocol

__all__ = ["issue", "read", "preview"]


def _pieces(source):
    """Yield legal non-empty byte chunks, or one ``None`` sentinel.

    A bytes-like object counts as a single chunk.  Empty chunks are
    skipped.  A non-bytes chunk, or a chunk longer than 64 B, is illegal;
    that yields ``None`` once and ends the pass.
    """
    if isinstance(source, (bytes, bytearray, memoryview)):
        source = (source,)
    try:
        iterator = iter(source)
    except TypeError:
        yield None
        return
    for chunk in iterator:
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            yield None
            return
        data = bytes(chunk)
        if not data:
            continue
        if len(data) > protocol.CHUNK_MAX:
            yield None
            return
        yield data


def _collect(source):
    """Join one pass of chunks; ``None`` when any chunk is illegal."""
    parts = []
    for piece in _pieces(source):
        if piece is None:
            return None
        parts.append(piece)
    return b"".join(parts)


def _shared_frame(samples, mask):
    """The one shared RT02 frame for a good volume's data."""
    bitmaps = protocol.bitmaps_from_mask(mask)
    cells = protocol.cells_from_bitmaps(bitmaps)
    return protocol.pack_frame(samples, bitmaps, cells)


def preview(lane, frame):
    """Return the trial-send frame station ``lane`` would send.

    The station keeps its own twelve reserved cells from the received
    frame, clears the four high bits of both bitmap words, recomputes
    all sixteen status cells from the two bitmaps and recomputes the
    CRC.  This keeps the item's selection and drops residue from an
    earlier item, so the next item may differ.  A frame failing
    validation yields ``None``; an illegal lane raises ``ValueError``.
    """
    protocol.check_lane(lane)
    parsed = protocol.parse_frame(frame)
    if parsed is None:
        return None
    samples, bitmaps, _cells = parsed
    bitmaps = (bitmaps[0] & protocol.CELL_MAX, bitmaps[1] & protocol.CELL_MAX)
    cells = protocol.cells_from_bitmaps(bitmaps)
    return protocol.pack_frame(samples, bitmaps, cells)


def issue(chunks, preview, emit):
    """Consume one stream, then trial-send and send only after stream end.

    ``chunks`` is a single-pass iterable of bytes pieces, each at most
    64 B; empty pieces are skipped.  Pieces are concatenated and cut into
    42-byte RT01 volumes; the stream must hold at least one volume and no
    trailing partial volume.

    Nothing is trial-sent or sent until the whole stream has been read
    and every volume validated.  A bad magic, an illegal mask,
    truncation, a trailing remainder or a CRC error makes this return
    ``False`` having called neither callback -- zero trial sends, zero
    sends.  The entry point holds no state, so the same outlet may
    receive another stream afterwards.

    For every good volume one shared 60-byte RT02 frame is built.  Each
    of the two stations is trial-sent once per item through
    ``preview(lane, frame)`` -- at most two trial sends per item -- and
    then ``emit(frame)`` sends that single shared frame.  Returns
    ``True`` once every volume has been sent.  A callback exception
    stops the run and returns ``False``.
    """
    if not callable(preview) or not callable(emit):
        raise TypeError("preview and emit must be callable")

    blob = _collect(chunks)
    if blob is None:
        return False
    if not blob or len(blob) % protocol.VOLUME_SIZE:
        return False

    volumes = []
    for start in range(0, len(blob), protocol.VOLUME_SIZE):
        parsed = protocol.parse_volume(blob[start:start + protocol.VOLUME_SIZE])
        if parsed is None:
            return False
        volumes.append(parsed)

    try:
        for samples, mask in volumes:
            frame = _shared_frame(samples, mask)
            for lane in protocol.LANE_IDS:
                preview(lane, frame)
            emit(frame)
    except Exception:
        return False
    return True


def read(chunks, lane):
    """Decode the shared frame station ``lane`` actually received.

    ``chunks`` is a single-pass iterable of bytes pieces, each at most
    64 B; empty pieces are skipped.  Together they must carry exactly one
    60-byte RT02 frame.

    Returns ``(originals, mask, span)``: the original 16-i16 tuple, the
    selection this station records (its own reserved bitmap limited to
    the low ten sample points; one cleared reserved bit is recovered
    from the status cell that still records the send), and the spread
    ``max - min`` over the selected sample values.  Selecting -32768
    and 32767 spans 65535; an empty selection spans ``None``.

    Returns ``None`` for a bad magic, a length other than 60 (truncated
    or trailing bytes), a CRC error, a bitmap outside its twelve
    reserved cells, an illegal status cell, cells that do not record
    the trial sends, or an erase outside the one allowed reserved cell.
    An illegal lane raises ``ValueError``.
    """
    protocol.check_lane(lane)

    blob = _collect(chunks)
    if blob is None:
        return None
    parsed = protocol.parse_frame(blob)
    if parsed is None:
        return None
    samples, bitmaps, cells = parsed

    # A receiver may have cleared one of this station's reserved cells
    # (a bitmap bit) while the status cells still record the sends, so
    # a point counts as selected whenever this lane's own bit survives
    # or, for a cleared bit, whenever the cell still records a send
    # beyond the other lane's contribution.
    other = 1 - lane
    mask = 0
    for index in range(protocol.MASK_BITS):
        if protocol.bit_of(bitmaps, lane, index):
            mask |= 1 << index
        elif cells[index] - protocol.bit_of(bitmaps, other, index) >= 1:
            mask |= 1 << index
    selected = [samples[index] for index in range(protocol.SAMPLE_COUNT)
                if mask & (1 << index)]
    span = None if not selected else max(selected) - min(selected)
    return samples, mask, span
