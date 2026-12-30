import socket
import unittest

import numpy as np

from doom_perception.env import FIRE, UP
from doom_perception.link import CHUNK, KEY, WHOLE, FrameInput, chunks
from doom_perception.play import Keys


def picture(seed):
    return np.random.default_rng(seed).integers(0, 256, (200, 320), np.uint8)


class Frames(unittest.TestCase):
    def setUp(self):
        self.input = FrameInput("127.0.0.1:0")
        self.addCleanup(self.input.sock.close)

    def feed(self, datagrams):
        return [got for d in datagrams if (got := self.input._take(d)) is not None]

    def test_chunks_make_the_frame_again(self):
        pal = np.zeros((256, 3), np.uint8)
        got = self.feed(chunks(7, picture(1), pal))
        self.assertEqual([seq for seq, _ in got], [7])
        np.testing.assert_array_equal(got[0][1], picture(1))

    def test_chunks_in_any_order(self):
        got = self.feed(reversed(list(chunks(7, picture(1)))))
        np.testing.assert_array_equal(got[0][1], picture(1))

    def test_repeated_chunk_does_not_hide_a_missing_one(self):
        parts = list(chunks(7, picture(1)))
        self.assertEqual(self.feed([parts[0], *parts[:-2], parts[-1]]), [])
        np.testing.assert_array_equal(self.feed([parts[-2]])[0][1], picture(1))

    def test_late_chunk_does_not_disturb_the_newer_frame(self):
        old, new = list(chunks(7, picture(1))), list(chunks(8, picture(2)))
        got = self.feed([*old[:-1], *new[:5], old[-1], *new[5:]])
        self.assertEqual([seq for seq, _ in got], [8])
        np.testing.assert_array_equal(got[0][1], picture(2))

    def test_sender_restart(self):
        self.feed(chunks(5000, picture(1)))
        self.assertEqual([seq for seq, _ in self.feed(chunks(0, picture(2)))], [0])

    def test_forwarded_whole_frame(self):
        got = self.feed([WHOLE.pack(b"DFRM", 9, 320, 200) + picture(3).tobytes()])
        np.testing.assert_array_equal(got[0][1], picture(3))

    def test_malformed_datagrams_are_ignored(self):
        body = bytes(100)
        bad = [
            b"",
            b"DSF1",
            b"DFRM" + body,
            CHUNK.pack(b"DSF1", 1, 320, 200, 0, 99, 0, 0) + body,
            CHUNK.pack(b"DSF1", 1, 640, 400, 0, 100, 0, 0) + body,
            CHUNK.pack(b"DSF1", 1, 320, 200, 63950, 100, 0, 0) + body,
        ]
        self.assertEqual(self.feed(bad), [])


class KeyPackets(unittest.TestCase):
    def setUp(self):
        self.engine = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(self.engine.close)
        self.engine.bind(("127.0.0.1", 0))
        self.engine.settimeout(0.2)

    def keys(self, armed=True):
        keys = Keys("127.0.0.1:%d" % self.engine.getsockname()[1], armed)
        self.addCleanup(keys.sock.close)
        return keys

    def received(self):
        out = []
        try:
            while True:
                out.append(KEY.unpack(self.engine.recv(64)))
        except TimeoutError:
            return out

    def test_only_changes_are_sent_and_letting_go_releases_all(self):
        keys = self.keys()
        keys.hold({UP})
        keys.hold({UP, FIRE})
        keys.hold(())
        self.assertEqual(
            self.received(), [(b"DKEY", 1, UP), (b"DKEY", 1, FIRE), (b"DKEY", 0, FIRE), (b"DKEY", 0, UP)]
        )

    def test_watch_only_sends_nothing(self):
        keys = self.keys(armed=False)
        keys.hold({UP})
        keys.hold(())
        self.assertEqual(self.received(), [])


if __name__ == "__main__":
    unittest.main()
