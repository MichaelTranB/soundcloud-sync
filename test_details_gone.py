"""A song whose file leaves while its details are looked up (the MP3 or AIFF switch made it into another file) is
skipped, not a PROBLEM for the whole run."""
import os, tempfile, unittest
from unittest import mock

import details, dj, genres


class Gone(unittest.TestCase):
    def test_file_left_mid_lookup(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as src:
            for n in ("a.wav", "b.mp3"):
                open(os.path.join(src, n), "wb").write(b"x")
            looked = []

            def look(d_, src_, rel, row):
                looked.append(rel)
                if rel == "a.wav":
                    os.remove(os.path.join(src, rel))  # converted to MP3 by the other job meanwhile
                return [], [], 0, True

            def missing(path):
                if not os.path.exists(path):
                    raise FileNotFoundError(path)
                return ["cover"]

            with mock.patch.object(details, "look", look), mock.patch.object(details, "missing", missing), \
                    mock.patch.object(details, "decide", lambda *a: ({}, [], [])), \
                    mock.patch.object(dj, "pair", lambda *a: {}), mock.patch.object(dj, "listing", lambda *a: []), \
                    mock.patch.object(genres, "load", lambda d: {"list": []}), \
                    mock.patch.object(genres, "lookup", lambda *a: {}):
                n = details.fill(d, src, ["a.wav", "b.mp3"], say=lambda t: None)
            self.assertEqual(looked, ["a.wav", "b.mp3"])  # the run went on to the next song
            self.assertIsNotNone(n)

    def test_other_errors_still_raise(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as src:
            open(os.path.join(src, "a.mp3"), "wb").write(b"x")

            def bad(path):
                raise ValueError("broken")

            with mock.patch.object(details, "missing", bad), mock.patch.object(dj, "pair", lambda *a: {}), \
                    mock.patch.object(dj, "listing", lambda *a: []), \
                    mock.patch.object(genres, "load", lambda d: {"list": []}), \
                    mock.patch.object(genres, "lookup", lambda *a: {}):
                with self.assertRaises(ValueError):
                    details.fill(d, src, ["a.mp3"], say=lambda t: None)


if __name__ == "__main__":
    unittest.main()
