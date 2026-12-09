"""Command line entry points for the shared retest card.

``verify`` runs the contract self-checks and exits non-zero on any
failure.  ``demo`` performs the real business run -- rejected volume,
resumed send on the same outlet, cold reads from both stations -- and
also exits non-zero when any of its checks fail.
"""

import sys

from . import protocol, card

USAGE = "usage: python3 -B -m retestcard {verify|demo}"


def _volume(samples=tuple(range(16)), mask=0b1011):
    return protocol.pack_volume(samples, mask)


def _frame(samples=None, mask=0b1011):
    if samples is None:
        samples = tuple(range(16))
    bitmaps = protocol.bitmaps_from_mask(mask)
    cells = protocol.cells_from_bitmaps(bitmaps)
    return protocol.pack_frame(samples, bitmaps, cells)


def _pieces(blob, size=11):
    return [blob[i:i + size] for i in range(0, len(blob), size)]


class _Outlet(object):
    """A single outlet receiving both stations' results."""

    def __init__(self):
        self.frames = []
        self.trials = []

    def preview(self, lane, frame):
        self.trials.append((lane, frame))
        return True

    def emit(self, frame):
        self.frames.append(frame)
        return True

    def reset(self):
        self.frames = []
        self.trials = []


def verify():
    """Run contract checks.  Returns 0 when every check passes."""
    failures = []
    ok_volume = _volume()
    ok_frame = _frame()

    outlet = _Outlet()
    if card.issue(_pieces(ok_volume), outlet.preview, outlet.emit) is not True:
        failures.append("good stream was not sent")
    if len(outlet.frames) != 1 or len(outlet.trials) != 2:
        failures.append("good stream did not trial-send twice and send once")
    if outlet.trials and outlet.trials[0][1] != outlet.frames[0]:
        failures.append("preview and emit frames disagree")

    # A bad CRC must produce zero trial sends and zero sends.
    bad = bytearray(ok_volume)
    bad[9] ^= 0xFF
    outlet.reset()
    if card.issue(_pieces(bytes(bad)), outlet.preview, outlet.emit) is not False:
        failures.append("bad CRC was not rejected")
    if outlet.trials or outlet.frames:
        failures.append("bad CRC caused a trial send or a send")

    # The same outlet resumes after the rejection.
    outlet.reset()
    if card.issue(_pieces(ok_volume), outlet.preview, outlet.emit) is not True:
        failures.append("outlet did not resume after rejection")
    if len(outlet.frames) != 1:
        failures.append("resumed outlet did not send")

    # Both stations read their received frame; the selection spans 3.
    frame = _frame()
    for lane in protocol.LANE_IDS:
        result = card.read(_pieces(frame), lane)
        if result is None:
            failures.append("lane %d could not read a good frame" % lane)
            continue
        if result[2] != 3:
            failures.append("lane %d span wrong for samples 0,1,3" % lane)
    span_frame = _frame(((-32768, 32767) + tuple(range(14))))
    if card.read(_pieces(span_frame), 0)[2] != 65535:
        failures.append("extreme selection did not span 65535")
    empty = protocol.pack_frame(tuple(range(16)), (0, 0), (0,) * 16)
    if card.read(_pieces(empty), 0)[2] is not None:
        failures.append("empty selection did not span None")

    # Illegal lanes raise, bad frames return None without sends.
    for lane in (-1, 2, True):
        try:
            card.read(_pieces(frame), lane)
        except ValueError:
            pass
        else:
            failures.append("illegal lane %r did not raise" % (lane,))
    for bad_frame in (b"RT01" + frame[4:], frame[:-1], frame + b"\x00"):
        if card.read(_pieces(bad_frame), 0) is not None:
            failures.append("bad frame was accepted")
        if card.preview(0, bad_frame) is not None:
            failures.append("bad frame was trial-sent")

    for message in failures:
        print("FAIL: %s" % message)
    if failures:
        print("verify: %d check(s) failed" % len(failures))
        return 1
    print("verify: all checks passed")
    return 0


def demo():
    """Show real business results; returns non-zero if a check fails."""
    errors = []
    outlet = _Outlet()

    print("== good stream: 1 volume, chunked <= 64 B ==")
    data = _volume()
    ok = card.issue(_pieces(data) , outlet.preview, outlet.emit)
    print("issue -> %r, frames=%d, trial sends=%d"
          % (ok, len(outlet.frames), len(outlet.trials)))
    if ok is not True or len(outlet.frames) != 1 or len(outlet.trials) != 2:
        errors.append("good stream misbehaved")

    print()
    print("== rejected volume: corrupted CRC ==")
    bad = bytearray(data)
    bad[10] ^= 0x80
    outlet.reset()
    rejected = card.issue(_pieces(bytes(bad)), outlet.preview, outlet.emit)
    print("issue -> %r, frames=%d, trial sends=%d"
          % (rejected, len(outlet.frames), len(outlet.trials)))
    if rejected is not False or outlet.frames or outlet.trials:
        errors.append("rejected volume produced output")

    print()
    print("== resumed send on the same outlet ==")
    outlet.reset()
    resumed = card.issue(_pieces(data), outlet.preview, outlet.emit)
    print("issue -> %r, frames=%d, trial sends=%d"
          % (resumed, len(outlet.frames), len(outlet.trials)))
    if resumed is not True or len(outlet.frames) != 1 or len(outlet.trials) != 2:
        errors.append("resume failed")
    frame = outlet.frames[0]
    print("shared frame: %d B, status cells %r"
          % (len(frame), protocol.parse_frame(frame)[2]))

    print()
    print("== cold reads on both stations ==")
    for lane in protocol.LANE_IDS:
        originals, mask, span = card.read(_pieces(frame), lane)
        print("lane %d -> originals[0:3]=%r mask=0b%s span=%r"
              % (lane, originals[:3], format(mask, "010b"), span))
        if span != 3:
            errors.append("lane %d span wrong" % lane)

    extreme = _frame((-32768, 32767) + tuple(range(14)))
    print("extreme sample read -> span=%r" % (card.read(_pieces(extreme), 0)[2],))
    if card.read(_pieces(extreme), 0)[2] != 65535:
        errors.append("extreme span wrong")

    print()
    print("== error checks exit non-zero ==")
    for label, action in (
        ("illegal lane", lambda: card.read(_pieces(frame), 2)),
        ("bad magic", lambda: card.read(_pieces(b"RT01" + frame[4:]), 0)),
        ("truncated frame", lambda: card.read(_pieces(frame[:-1]), 0)),
    ):
        try:
            value = action()
        except ValueError as exc:
            print("%s -> ValueError(%s)" % (label, exc))
            continue
        print("%s -> %r" % (label, value))
        if value is not None:
            errors.append("%s not rejected" % label)

    for message in errors:
        print("FAIL: %s" % message)
    if errors:
        print("demo: %d check(s) failed" % len(errors))
        return 1
    print("demo: all checks passed")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1 or argv[0] not in ("verify", "demo"):
        print(USAGE, file=sys.stderr)
        return 2
    if argv[0] == "verify":
        return verify()
    return demo()


if __name__ == "__main__":
    sys.exit(main())
