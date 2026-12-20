"""Checks for the main page's playlist line (download_status.py): the playlist's songs in its order, the one being
downloaded with its percent, read from two small files only. Run with the private Python:

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_download_status

Temp folders only: nothing of yours is touched."""
import json, os, tempfile, unittest

import download_status as ds

URL = "https://soundcloud.com/me/sets/mix"


class Rows(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        lines = [json.dumps({"id": i, "webpage_url": f"https://soundcloud.com/a/s{i}", "uploader": "A", "title": f"S{i}"})
                 for i in (1, 2, 3)]
        ds.soundcloud(self.dir, URL, lines + ["not json", json.dumps({"id": "x", "url": "u"})])

    def read(self, name):
        try:
            with open(os.path.join(self.dir, name)) as f:
                return f.read()
        except OSError:
            return ""

    def rows(self, phase="soundcloud", have=(), buy=()):
        return ds.rows(self.dir, URL, list(have), list(buy), phase, self.read, {})

    def test_order_and_states(self):
        have = [{"link": "https://soundcloud.com/a/s1", "file": "A - S1.mp3"}]
        with open(os.path.join(self.dir, ds.PROGRESS_FILE), "w") as f:
            f.write("[download] Downloading item 2 of 3\nCRATE_PROGRESS 2 500 1000\n")
        got = self.rows(have=have)
        self.assertEqual([r["name"] for r in got], ["A - S1", "A - S2", "A - S3"])
        self.assertEqual([r["state"] for r in got], ["complete", "downloading", "checking"])
        self.assertEqual(got[1]["percent"], 50)
        self.assertNotIn("percent", got[2])

    def test_after_the_pass_the_to_get_list_says(self):
        buy = [{"link": "https://soundcloud.com/a/s3", "state": "missing", "why": "Not found"}]
        got = self.rows(phase="", buy=buy)
        self.assertEqual([r["state"] for r in got], ["missing", "missing", "missing"])
        self.assertEqual(got[2]["why"], "Not found")

    def test_other_playlist_or_bad_files_show_nothing(self):
        self.assertEqual(ds.rows(self.dir, URL + "2", [], [], "", self.read, {}), [])
        for bad in ("[1, 2]", "{", json.dumps({"url": URL, "tracks": "x"})):
            with open(os.path.join(self.dir, ds.MANIFEST), "w") as f:
                f.write(bad)
            self.assertEqual(self.rows(), [])

    def test_progress_file_is_read_only_in_part(self):
        with open(os.path.join(self.dir, ds.PROGRESS_FILE), "w") as f:
            f.write("x" * 100_000 + "\nCRATE_PROGRESS 2 1 2\n")
        self.assertEqual(ds.now(self.dir, [{}] * 3), ({}, 0))

    def test_listing_links_cached_until_it_changes(self):
        path = os.path.join(self.dir, ".listing")
        with open(path, "w") as f:
            f.write(json.dumps({"id": 1, "webpage_url": "https://soundcloud.com/a/new1"}) + "\n")
        self.assertEqual(ds.listing_links(self.dir), {"1": "https://soundcloud.com/a/new1"})
        with open(path, "a") as f:
            f.write(json.dumps({"id": 2, "webpage_url": "https://soundcloud.com/a/new2"}) + "\n")
        self.assertEqual(ds.listing_links(self.dir)["2"], "https://soundcloud.com/a/new2")


if __name__ == "__main__":
    unittest.main()
