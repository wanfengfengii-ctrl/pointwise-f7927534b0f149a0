# retestcard — shared retest card

Both old stations read the RT01 source volume correctly but never
performed the retest. This package drives both stations through their
trial sends, sends one shared RT02 frame per item, and reads that frame
back on either station.

## API

```python
from retestcard import issue, preview, read, protocol

issue(chunks, preview, emit)   # sending gate
read(chunks, lane)             # station cold read
preview(lane, frame)           # trial-send frame for a station
```

`issue` and `read` consume a single pass of bytes pieces (each ≤ 64 B,
empty pieces skipped). A bytes object counts as one piece.

## RT01 source volume (42 bytes)

| offset | size | field |
|-------:|-----:|-------|
| 0  | 4  | magic `b"RT01"` |
| 4  | 32 | 16 little-endian i16 originals, sample points 0..15 |
| 36 | 2  | little-endian u16 retest mask |
| 38 | 4  | little-endian CRC32 over bytes 0..37 |

The retest mask uses its low ten bits for zero-based sample points 0..9;
bits 10..15 must be zero. Originals are carried unchanged.

## RT02 shared frame (60 bytes)

| offset | size | field |
|-------:|-----:|-------|
| 0  | 4  | magic `b"RT02"` |
| 4  | 2  | lane 0 little-endian u16 reserved bitmap, bits 0..11 |
| 6  | 2  | lane 1 little-endian u16 reserved bitmap, bits 0..11 |
| 8  | 48 | 16 groups: little-endian i16 original + u8 status cell |
| 56 | 4  | little-endian CRC32 over bytes 0..55 |

All integers are little-endian and the CRC always covers the bytes
before the CRC tail.

### Status cells (public encoding)

`0` = void (no trial send), `1` = once (one trial send), `2` = twice
(two trial sends). A cell for sample point `i` equals the number of
lane bitmaps whose reserved cell `i` is set, so cells of points that
were actually trial-sent are 1 or 2 and the bitmaps faithfully record
the trial sends. The encoding is exported as `protocol.STATUS_ENCODING`
with `protocol.encode_status`, `protocol.decode_status` and
`protocol.status_name`.

### Reserved cells and erasing

Each station keeps twelve reserved bitmap cells (bits 0..11); the
remaining four bitmap bits are cleared. The same frame is shared by
both stations, and a receiver may additionally clear any one reserved
cell and rewrite the frame; every rewrite recomputes the CRC. The
sender keeps its twelve cells fixed per item and clears the rest, so a
later item may differ.

## Behaviour

* `issue` buffers and validates the **whole stream** before any trial
  send. A bad magic, illegal mask, truncation, trailing bytes or CRC
  error returns `False` with zero trial sends and zero sends; the same
  outlet may then receive another stream (the entry point is stateless).
* Each item is trial-sent at most twice (once per station through
  `preview(lane, frame)`); a good volume then sends exactly one shared
  60-byte frame via `emit(frame)` and returns `True`.
* `read` returns `(originals, mask, span)` from the actually received
  frame: the 16-i16 tuple, the selection the station records, and
  `max - min` over the selected sample values (`-32768`/`32767` give
  65535; an empty selection gives `None`).
* Bad magic, wrong length, CRC error, bitmap outside its twelve cells,
  illegal cell value, cells that do not record the trial sends, or an
  erase outside the single allowed reserved cell make `read` return
  `None`. An illegal lane raises `ValueError`.

## Running

```bash
python3 -B -m retestcard verify   # contract self-checks, non-zero on failure
python3 -B -m retestcard demo     # real business run, non-zero on failure
python3 -B -m unittest discover -s tests
```

The repository root `.pointwise-runtime.json` registers `verify`,
`demo`, and an empty `setup` list.
