"""Tests for the shared retest card."""

import unittest

from retestcard import protocol
from retestcard.card import issue, preview, read


def values(*edits):
    base = list(range(16))
    for index, value in edits:
        base[index] = value
    return tuple(base)


def volume(sample_values=tuple(range(16)), mask=0b1011):
    return protocol.pack_volume(sample_values, mask)


def good_frame(sample_values=None, mask=0b1011):
    if sample_values is None:
        sample_values = tuple(range(16))
    bitmaps = protocol.bitmaps_from_mask(mask)
    cells = protocol.cells_from_bitmaps(bitmaps)
    return protocol.pack_frame(sample_values, bitmaps, cells)


def with_bitmaps(frame, bitmaps):
    parsed = protocol.parse_frame(frame)
    return protocol.pack_frame(parsed[0], bitmaps,
                               protocol.cells_from_bitmaps(bitmaps))


def clear_bitmap_bit(frame, index, lane=0):
    """Clear one reserved bitmap bit of one lane, keeping status cells."""
    parsed = protocol.parse_frame(frame)
    bitmaps = list(parsed[1])
    bitmaps[lane] &= ~(1 << index)
    return protocol.pack_frame(parsed[0], tuple(bitmaps), parsed[2])


class VolumeTests(unittest.TestCase):
    def test_round_trip(self):
        data = volume()
        self.assertEqual(len(data), 42)
        self.assertEqual(protocol.parse_volume(data), (tuple(range(16)), 0b1011))

    def test_bad_magic(self):
        self.assertIsNone(protocol.parse_volume(b"RT02" + volume()[4:]))

    def test_truncated(self):
        self.assertIsNone(protocol.parse_volume(volume()[:-1]))

    def test_trailing(self):
        self.assertIsNone(protocol.parse_volume(volume() + b"\x00"))

    def test_crc(self):
        data = bytearray(volume())
        data[5] ^= 0xFF
        self.assertIsNone(protocol.parse_volume(bytes(data)))

    def test_illegal_mask(self):
        body = protocol.RT01_MAGIC + bytes(32) + (0x0400).to_bytes(2, "little")
        body += protocol.crc32(body).to_bytes(4, "little")
        self.assertIsNone(protocol.parse_volume(body))

    def test_extremes(self):
        data = protocol.pack_volume(values((0, -32768), (1, 32767)), 0b11)
        self.assertEqual(protocol.parse_volume(data)[0][:2], (-32768, 32767))


class FrameTests(unittest.TestCase):
    def test_round_trip(self):
        frame = good_frame()
        self.assertEqual(len(frame), 60)
        parsed = protocol.parse_frame(frame)
        self.assertEqual(parsed[0], tuple(range(16)))
        self.assertEqual(parsed[1], (0b1011, 0b1011))

    def test_status_cells(self):
        cells = protocol.parse_frame(good_frame())[2]
        self.assertEqual(cells[:4], (2, 2, 0, 2))
        self.assertEqual(cells[4:], (0,) * 12)

    def test_bad_magic(self):
        self.assertIsNone(protocol.parse_frame(b"RT01" + good_frame()[4:]))

    def test_bad_crc(self):
        data = bytearray(good_frame())
        data[10] ^= 1
        self.assertIsNone(protocol.parse_frame(bytes(data)))

    def test_bitmap_high_bits(self):
        data = bytearray(good_frame())
        data[4] = 0x10
        data[56:60] = protocol.crc32(bytes(data[:56])).to_bytes(4, "little")
        self.assertIsNone(protocol.parse_frame(bytes(data)))

    def test_illegal_cell(self):
        data = bytearray(good_frame())
        data[8 + 3 * 2 + 2] = 7  # cell 2 = 7, outside the public encoding
        data[56:60] = protocol.crc32(bytes(data[:56])).to_bytes(4, "little")
        self.assertIsNone(protocol.parse_frame(bytes(data)))

    def test_cells_must_match_bitmaps(self):
        frame = protocol.pack_frame(tuple(range(16)), (0b1011, 0b1011),
                                    (0,) * 16)
        self.assertIsNone(protocol.parse_frame(frame))

    def test_single_erase_allowed(self):
        frame = clear_bitmap_bit(good_frame(), 3)
        parsed = protocol.parse_frame(frame)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed[1][0] & (1 << 3), 0)
        self.assertEqual(parsed[2][3], 2)

    def test_erase_outside_reserved(self):
        frame = protocol.pack_frame(tuple(range(16)), (0, 0),
                                    (0,) * 12 + (1,) + (0,) * 3)
        self.assertIsNone(protocol.parse_frame(frame))

    def test_two_erasures_rejected(self):
        parsed = protocol.parse_frame(good_frame())
        bitmaps = (parsed[1][0] & ~0b1, parsed[1][1] & ~0b1000)
        cells = tuple(c + (1 if i in (0, 3) else 0)
                      for i, c in enumerate(protocol.cells_from_bitmaps(bitmaps)))
        frame = protocol.pack_frame(parsed[0], bitmaps, cells)
        self.assertIsNone(protocol.parse_frame(frame))


class PreviewTests(unittest.TestCase):
    def test_frame_is_valid_and_keeps_selection(self):
        out = preview(0, good_frame(mask=0b1011))
        parsed = protocol.parse_frame(out)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed[0], tuple(range(16)))
        self.assertEqual(protocol.selection_mask(parsed[1]), 0b1011)

    def test_drops_previous_reserved_cells(self):
        # An earlier item left cells 2 and 3 set; the new item selects 0b11.
        out = preview(0, good_frame(mask=0b11))
        bitmaps = protocol.parse_frame(out)[1]
        self.assertEqual(bitmaps[0], 0b11)
        self.assertEqual(bitmaps[1], 0b11)

    def test_bad_lane(self):
        with self.assertRaises(ValueError):
            preview(2, good_frame())

    def test_bad_frame(self):
        self.assertIsNone(preview(0, b"nope"))


class IssueTests(unittest.TestCase):
    def setUp(self):
        self.frames = []
        self.trials = []

    def collector(self, lane, frame):
        self.trials.append((lane, frame))
        return True

    def emitter(self, frame):
        self.frames.append(frame)
        return True

    def run_issue(self, data, chunk=7):
        pieces = [data[i:i + chunk] for i in range(0, len(data), chunk)]
        return issue(pieces, self.collector, self.emitter)

    def test_good_stream(self):
        self.assertTrue(self.run_issue(volume()))
        self.assertEqual(len(self.frames), 1)
        self.assertEqual(len(self.trials), 2)
        self.assertEqual(sorted(lane for lane, _ in self.trials), [0, 1])
        self.assertEqual(self.frames[0], self.trials[0][1])
        self.assertEqual(len(self.frames[0]), 60)

    def test_two_volumes(self):
        self.assertTrue(self.run_issue(volume() + volume(values((0, 42)), 0b01)))
        self.assertEqual(len(self.frames), 2)
        self.assertEqual(len(self.trials), 4)

    def test_empty_chunks_skipped(self):
        data = volume()
        pieces = [b"", data[:10], b"", data[10:], b""]
        self.assertTrue(issue(pieces, self.collector, self.emitter))
        self.assertEqual(len(self.frames), 1)

    def test_bad_crc_no_calls(self):
        data = bytearray(volume())
        data[8] ^= 1
        self.assertFalse(self.run_issue(bytes(data)))
        self.assertEqual(self.frames, [])
        self.assertEqual(self.trials, [])

    def test_truncation_no_calls(self):
        self.assertFalse(self.run_issue(volume()[:-3]))
        self.assertEqual(self.frames, [])
        self.assertEqual(self.trials, [])

    def test_trailing_no_calls(self):
        self.assertFalse(self.run_issue(volume() + b"\x00"))
        self.assertEqual(self.frames, [])

    def test_second_bad_volume_cancels_first(self):
        bad = bytearray(volume())
        bad[9] ^= 1
        self.assertFalse(self.run_issue(volume() + bytes(bad)))
        self.assertEqual(self.frames, [])
        self.assertEqual(self.trials, [])

    def test_single_bytes_chunk(self):
        self.assertTrue(issue(volume(), self.collector, self.emitter))
        self.assertEqual(len(self.frames), 1)

    def test_empty_only_stream(self):
        self.assertFalse(issue([b"", b"", b""], self.collector, self.emitter))
        self.assertEqual(self.frames, [])

    def test_chunk_at_size_limit(self):
        data = volume() + volume(values((0, 7)), 0b1)
        self.assertEqual(len(data), 84)
        # 64 B is the maximum accepted; 64 + 20 spans the two volumes.
        self.assertTrue(issue([data[:64], data[64:]], self.collector,
                              self.emitter))
        self.assertEqual(len(self.frames), 2)

    def test_chunk_over_limit_rejected(self):
        data = volume() + bytes(23)  # 65 bytes
        self.assertFalse(issue([data], self.collector, self.emitter))
        self.assertEqual(self.frames, [])

    def test_oversized_chunk_rejected(self):
        self.assertFalse(issue([volume() + bytes(30)], self.collector,
                               self.emitter))
        self.assertEqual(self.frames, [])

    def test_empty_stream(self):
        self.assertFalse(issue([], self.collector, self.emitter))
        self.assertEqual(self.frames, [])

    def test_preview_failure_stops(self):
        def broken(lane, frame):
            raise RuntimeError("trial send failed")

        self.assertFalse(issue([volume()], broken, self.emitter))
        self.assertEqual(self.frames, [])

    def test_emit_failure_reported(self):
        def broken_emit(frame):
            raise RuntimeError("outlet down")

        self.assertFalse(issue([volume()], self.collector, broken_emit))

    def test_resumes_after_failure(self):
        self.assertFalse(self.run_issue(b"junk" + volume()))
        self.frames.clear()
        self.trials.clear()
        self.assertTrue(self.run_issue(volume()))
        self.assertEqual(len(self.frames), 1)


class ReadTests(unittest.TestCase):
    def test_reads_good_frame(self):
        frame = good_frame(values((0, -32768), (1, 32767)))
        result = read([frame[:20], frame[20:]], 0)
        originals, mask, span = result
        self.assertEqual(originals[0], -32768)
        self.assertEqual(originals[1], 32767)
        self.assertEqual(mask, 0b1011)
        self.assertEqual(span, 65535)

    def test_empty_selection(self):
        frame = protocol.pack_frame(tuple(range(16)), (0, 0), (0,) * 16)
        self.assertEqual(read([frame], 0), (tuple(range(16)), 0, None))

    def test_lane_sees_own_bitmap(self):
        frame = protocol.pack_frame(tuple(range(16)), (0b1, 0b100),
                                    (1, 0, 1) + (0,) * 13)
        self.assertEqual(read([frame], 0)[1], 0b1)
        self.assertEqual(read([frame], 1)[1], 0b100)

    def test_erased_bit_recovered(self):
        frame = clear_bitmap_bit(good_frame(mask=0b11), 1, lane=0)
        self.assertIsNotNone(protocol.parse_frame(frame))
        self.assertEqual(read([frame], 0)[1], 0b11)

    def test_bad_frames(self):
        self.assertIsNone(read([b"RT01" + good_frame()[4:]], 0))
        self.assertIsNone(read([good_frame()[:-1]], 0))
        self.assertIsNone(read([good_frame() + b"\x00"], 0))

    def test_bad_lane(self):
        with self.assertRaises(ValueError):
            read([good_frame()], 2)


if __name__ == "__main__":
    unittest.main()
