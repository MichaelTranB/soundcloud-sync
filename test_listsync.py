"""Your playlists and the phone's kept the same (listsync.py): what each side changed comes together, nothing is lost,
nothing is sent when nothing moved; and the phone's changes made at home as the cloud makes them (listops.js).
Temp folders and a made-up cloud only.

    ~/.local/share/crate-dj/python/bin/python3 -m unittest test_listsync"""
import copy, json, os, random, shutil, subprocess, sys, tempfile, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("REKORDBOX_DB", os.path.join(tempfile.gettempdir(), "crate-test-no-such", "master.db"))

import dj, listsync, myplaylists as mp  # noqa: E402

NODE = shutil.which("node")


class Conflict(Exception):
    status = 409


class Cloud:
    """What cloud/src/mylists.js keeps for one account, and what it was asked."""
    def __init__(self):
        self.v, self.lists, self.gone, self.asked, self.before_post = 0, [], {}, [], None

    @property
    def state(self):
        return {"v": self.v, "who": "acct1"}

    def call(self, method, path, body=None):
        self.asked.append((method, copy.deepcopy(body)))
        if method == "GET":
            return copy.deepcopy({"v": self.v, "who": "acct1", "lists": self.lists, "gone": self.gone})
        if self.before_post:
            f, self.before_post = self.before_post, None
            f()
        if body["v"] != self.v:
            raise Conflict()
        for i in body["gone"]:
            self.delete(i, bump=False)
        for p in json.loads(json.dumps(body["put"])):
            at = next((n for n, q in enumerate(self.lists) if q["id"] == p["id"]), None)
            if at is None:
                self.lists.insert(0, p)
            else:
                self.lists[at] = p
            self.gone.pop(p["id"], None)
        if body.get("order"):
            at = {i: n for n, i in enumerate(body["order"])}
            self.lists.sort(key=lambda p: at.get(p["id"], -1))
        self.v += 1
        return {"v": self.v}

    # the phone
    def get(self, id):
        return next(p for p in self.lists if p["id"] == id)

    def set(self, id, **k):
        self.get(id).update({"t": time.time(), **k})
        self.v += 1

    def make(self, id, name, items, **k):
        self.lists.insert(0, {"id": id, "name": name, "usb": True, "t": time.time(), "items": items, **k})
        self.v += 1

    def delete(self, id, bump=True):
        self.lists = [p for p in self.lists if p["id"] != id]
        self.gone[id] = time.time()
        self.v += bump


class Temp(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="crate-lsync-")
        self.src = os.path.join(self.d, "music")
        os.makedirs(self.src)
        self.c, self.said = Cloud(), []

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)  # (its own temp folder: nothing is left behind, in the Trash or anywhere)

    def run_(self, songs=None, d=None):
        self.c.asked = []
        return listsync.run(d or self.d, self.src, self.c.state, self.c.call, songs, self.said.append)

    def make(self, name, items, d=None):
        return mp.create(d or self.d, name, items)[0]["id"]

    def here(self, d=None):
        return [(p["name"], [mp.key(i) for i in p["items"]]) for p in mp.load(d or self.d)["lists"]]

    def there(self):
        return [(p["name"], [listsync.wkey(i) for i in p["items"]]) for p in self.c.lists]


class Round(Temp):
    def test_up_then_quiet_then_down(self):
        self.assertFalse(self.run_())
        self.assertEqual(self.c.asked, [])  # (no playlists anywhere: nothing asked)
        a = self.make("One", ["a.mp3", "b.mp3"])
        self.make("Two", ["c.mp3"])
        self.make("Three", [])
        self.assertFalse(self.run_())
        self.assertEqual(self.there(), self.here())
        self.assertEqual([p["name"] for p in self.c.lists], ["Three", "Two", "One"])
        self.assertNotIn("order", self.c.asked[-1][1])  # (new ones land in their order by themselves)
        self.run_()
        self.assertEqual(self.c.asked, [])  # (nothing moved: nothing asked)
        self.c.set(a, items=["b.mp3", "a.mp3", "x.mp3"], name="Uno")
        self.assertTrue(self.run_())
        self.assertEqual(self.here()[-1], ("Uno", ["b.mp3", "a.mp3", "x.mp3"]))
        self.assertEqual([m for m, _ in self.c.asked], ["GET"])
        self.run_()
        self.assertEqual(self.c.asked, [])

    def test_made_on_the_phone_and_deleted_there(self):
        self.make("Mac", ["a.mp3"])
        self.run_()
        self.c.make("abcdef0001", "Phone", ["b.mp3", {"url": "https://soundcloud.com/x/y", "title": "Y"}], usb=False)
        self.assertTrue(self.run_())
        self.assertEqual(self.here(), [("Phone", ["b.mp3", "https://soundcloud.com/x/y"]), ("Mac", ["a.mp3"])])
        self.assertEqual(mp.load(self.d)["lists"][0]["usb"], False)
        self.assertEqual([n for _, n, _ in mp.deck(self.d, [{"rel": "a.mp3"}, {"rel": "b.mp3"}])], ["Mac"])  # (off the USB)
        self.c.delete("abcdef0001")
        self.assertTrue(self.run_())
        self.assertEqual(self.here(), [("Mac", ["a.mp3"])])
        self.run_()
        self.assertEqual(self.c.asked, [])

    def test_deleted_here_goes_there_unless_changed_there(self):
        a, b = self.make("A", ["a.mp3"]), self.make("B", ["b.mp3"])
        self.run_()
        mp.delete(self.d, a)
        self.run_()
        self.assertEqual(self.there(), [("B", ["b.mp3"])])
        mp.delete(self.d, b)
        self.c.set(b, items=["b.mp3", "new.mp3"])
        self.run_()
        self.assertEqual(self.here(), [("B", ["b.mp3", "new.mp3"])])  # (edited on the phone since: kept)
        self.assertEqual(self.there(), self.here())

    def test_deleted_there_but_changed_here_stays_on_both(self):
        a = self.make("A", ["a.mp3"])
        self.run_()
        self.c.delete(a)
        mp.add(self.d, a, ["z.mp3"])
        self.run_()
        self.assertEqual(self.here(), [("A", ["a.mp3", "z.mp3"])])
        self.assertEqual(self.there(), self.here())

    def test_both_changed_one_list(self):
        a = self.make("A", ["1", "2", "3", "4"])
        self.run_()
        mp.add(self.d, a, ["mac"])
        mp.remove(self.d, a, ["2"])
        self.c.set(a, items=["4", "1", "phone", "2", "3"], name="Set")
        self.run_()
        name, items = self.here()[0]
        self.assertEqual(name, "Set")
        self.assertEqual(set(items), {"1", "3", "4", "mac", "phone"})  # (2 taken out here, both new ones in)
        self.assertLess(items.index("4"), items.index("1"))  # (the order put on the phone)
        self.assertEqual(self.there(), self.here())

    def test_an_order_put_here_stays_when_the_phone_only_added(self):
        a = self.make("A", ["1", "2", "3"])
        self.run_()
        mp.move(self.d, a, ["3", "1", "2"])
        self.c.set(a, items=["1", "2", "3", "4"])
        self.run_()
        self.assertEqual(self.here()[0][1], ["3", "4", "1", "2"])  # (the new one stays after what it was put after)
        self.assertEqual(self.there(), self.here())

    def test_a_second_mac_or_a_new_record_loses_nothing(self):
        self.make("A", ["a.mp3"])
        self.run_()
        two = os.path.join(self.d, "two")
        os.makedirs(two)
        self.make("B", ["b.mp3"], d=two)
        self.make("a", ["z.mp3"], d=two)
        self.run_(d=two)
        self.assertEqual(sorted(n for n, _ in self.here(two)), ["A", "B", "a (2)"] if ("A", ["a.mp3"]) in self.here(two) else ["A (2)", "B", "a"])
        self.assertEqual(len(self.c.lists), 3)
        self.run_()
        self.assertEqual(sorted(self.here()), sorted(self.here(two)))

    def test_no_playlists_file_never_empties_the_account(self):
        self.make("A", ["a.mp3"])
        self.run_()
        os.rename(os.path.join(self.d, mp.FILE), os.path.join(self.d, "lost"))
        self.assertTrue(self.run_())
        self.assertEqual(self.here(), [("A", ["a.mp3"])])
        with open(os.path.join(self.d, mp.FILE), "w") as f:
            f.write("{broken")
        self.assertFalse(self.run_())
        self.assertEqual(self.c.asked, [])  # (a file that won't read: nothing is taken from it)
        self.assertEqual(len(self.c.lists), 1)

    def test_another_account(self):
        self.make("A", ["a.mp3"])
        self.run_()
        self.c = Cloud()
        listsync.run(self.d, self.src, {"v": 0, "who": "acct2"}, lambda *a: {**self.c.call(*a), **({"who": "acct2"} if a[0] == "GET" else {})})
        self.assertEqual([p["name"] for p in self.c.lists], ["A"])

    def test_somebody_changed_it_meanwhile(self):
        a = self.make("A", ["a.mp3"])
        self.run_()
        mp.add(self.d, a, ["mac.mp3"])
        self.c.before_post = lambda: self.c.set(a, items=["a.mp3", "phone.mp3"])
        self.assertTrue(self.run_())
        self.assertEqual(set(self.here()[0][1]), {"a.mp3", "mac.mp3", "phone.mp3"})
        self.assertEqual(self.there(), self.here())
        self.assertEqual([m for m, _ in self.c.asked], ["POST", "GET", "POST"])

    def test_names_swapped(self):
        a, b = self.make("A", []), self.make("B", [])
        self.run_()
        mp.rename(self.d, a, "tmp")
        mp.rename(self.d, b, "A")
        mp.rename(self.d, a, "B")
        self.run_()
        self.assertEqual({p["id"]: p["name"] for p in self.c.lists}, {a: "B", b: "A"})
        self.run_()
        self.assertEqual(self.c.asked, [])

    def test_one_name_made_on_both_the_older_keeps_it(self):
        self.make("Set", ["a.mp3"])
        time.sleep(1.1)  # (made: whole seconds)
        self.c.make("cccccc01", "Set", ["b.mp3"])
        self.run_()
        self.assertEqual(sorted(self.here()), [("Set", ["a.mp3"]), ("Set (2)", ["b.mp3"])])
        self.c.make("cccccc02", "Late", ["c.mp3"], t=time.time() - 500)  # (made on the phone before the Mac's own)
        self.make("late", ["d.mp3"])
        self.run_()
        self.assertEqual(sorted(self.here()), [("Late", ["c.mp3"]), ("Set", ["a.mp3"]), ("Set (2)", ["b.mp3"]), ("late (2)", ["d.mp3"])])
        # one had by both keeps its name, whenever it was made
        with mp._edit(self.d, mine=False) as v:
            mp.find(v, "cccccc02")["made"] = int(time.time()) + 900
        self.c.make("cccccc03", "Late", ["e.mp3"], t=time.time() - 900)
        self.run_()
        self.assertIn(("Late", ["c.mp3"]), self.here())
        self.assertIn(("Late (3)", ["e.mp3"]), self.here())
        self.assertEqual(self.there(), self.here())

    def test_order_of_the_playlists(self):
        a, b, c = self.make("A", []), self.make("B", []), self.make("C", [])
        self.run_()
        mp.order(self.d, [a, b, c])
        self.run_()
        self.assertEqual([p["name"] for p in self.c.lists], ["A", "B", "C"])
        self.c.lists.reverse()
        self.c.v += 1
        self.run_()
        self.assertEqual([n for n, _ in self.here()], ["C", "B", "A"])
        self.run_()
        self.assertEqual(self.c.asked, [])

    def test_a_song_renamed_or_landed_keeps_its_place(self):
        a = self.make("A", ["x/one.wav", "x/two.wav"])
        with mp._edit(self.d) as v:
            v["lists"][0]["items"].insert(1, {"url": "https://soundcloud.com/q/r", "artist": "Q", "title": "R"})
        self.run_()
        t = self.c.get(a)["t"]
        songs = [{"rel": r, "url": u, "key": r, "secs": 0} for r, u in (("x/one.aiff", ""), ("x/two.wav", ""), ("x/r.mp3", "https://soundcloud.com/q/r"))]
        with mock.patch.object(dj, "moves", return_value={"x/one.wav": "x/one.aiff"}):
            mp.fill(self.d, self.src, songs)
            self.assertEqual(self.here()[0][1], ["x/one.aiff", "x/r.mp3", "x/two.wav"])
            # the phone moved the same songs meanwhile, by what it knew them by
            old = self.c.get(a)["items"]
            self.c.set(a, items=[old[2], old[1], old[0]], t=t)
            self.run_(lambda: songs)
        self.assertEqual(self.here()[0][1], ["x/two.wav", "x/r.mp3", "x/one.aiff"])
        self.assertEqual(self.there(), self.here())
        self.assertEqual(self.c.get(a)["items"][2], {"rel": "x/one.aiff", "was": "x/one.wav"})
        self.run_(lambda: songs)
        self.assertEqual(self.c.asked, [])

    def test_what_opens_a_private_song_stays_on_this_mac(self):
        full, bare = "https://soundcloud.com/q/private/s-AbC123xyz", "https://soundcloud.com/q/private"
        a = self.make("A", ["a.mp3", "b.mp3"])
        with mp._edit(self.d) as v:
            v["lists"][0]["items"].insert(1, {"url": full, "title": "R"})
        self.run_()
        self.assertNotIn("s-AbC", json.dumps(self.c.asked) + json.dumps(self.c.lists) + json.dumps(listsync.look(self.d)))
        self.assertEqual(self.there(), [("A", ["a.mp3", bare, "b.mp3"])])
        self.run_()
        self.assertEqual(self.c.asked, [])
        got = self.c.get(a)["items"]  # (moved on the phone: the same song here, still with its whole link)
        self.c.set(a, items=[got[1], got[0], got[2]])
        self.run_()
        self.assertEqual(self.here(), [("A", [full, "a.mp3", "b.mp3"])])
        listsync.apply(self.d, [{"id": "m1", "op": "move", "list": a, "keys": [bare], "after": "a.mp3"},
                                {"id": "m2", "op": "add", "list": a, "items": [{"url": bare, "title": "R"}]}])
        self.assertEqual(self.here(), [("A", ["a.mp3", full, "b.mp3"])])
        self.run_()
        self.c.delete(a)
        self.run_()
        self.assertEqual(self.here(), [])

    def test_a_smartlist_goes_up_filled_and_only_its_usb_comes_back(self):
        songs = [{"rel": f"{n}.mp3", "key": f"{n}.mp3", "genre": "House", "bpm": 120 + n, "name": str(n), "added": n} for n in range(3)]
        with mock.patch.object(mp, "view", return_value=[{"id": "5a5a5a5a5a", "items": [{"rel": "2.mp3"}, {"rel": "1.mp3"}]}]):
            with mp._edit(self.d) as v:
                v["lists"].append({"id": "5a5a5a5a5a", "name": "House", "items": [], "made": 1, "rules": {"all": []}})
            self.run_(lambda: songs)
            self.assertEqual(self.there(), [("House", ["2.mp3", "1.mp3"])])
            self.assertTrue(self.c.lists[0]["smart"])
            self.c.set("5a5a5a5a5a", usb=False)
            self.run_(lambda: songs)
        p = mp.load(self.d)["lists"][0]
        self.assertEqual((p["usb"], p["items"], p["name"]), (False, [], "House"))
        self.c.make("6b6b6b6b6b", "Other Mac's", ["9.mp3"], smart=True)
        with mock.patch.object(mp, "view", return_value=[{"id": "5a5a5a5a5a", "items": [{"rel": "2.mp3"}, {"rel": "1.mp3"}]}]):
            self.run_(lambda: songs)
            self.run_(lambda: songs)
        self.assertEqual(len(self.here()), 1)
        self.assertEqual(len(self.c.lists), 2)  # (another Mac's: not taken, not deleted)

    def test_a_big_change_goes_in_parts(self):
        for n in range(4):
            self.make(f"L{n}", [f"{n}/{i} {'x' * 60}.mp3" for i in range(300)])
        with mock.patch.object(listsync, "PUT_MAX", 30_000):
            self.run_()
        self.assertGreater(len(self.c.asked), 2)
        self.assertEqual(self.there(), self.here())
        self.run_()
        self.assertEqual(self.c.asked, [])

    def test_anything_at_all_ends_the_same_on_both(self):
        """Made-up changes on both sides, many rounds: after two quiet rounds both have the same, and a song added on
        either side and never taken out is there."""
        rnd = random.Random(7)
        for game in range(25):
            self.c, n = Cloud(), 0
            f = os.path.join(self.d, mp.FILE)
            if os.path.exists(f):
                os.rename(f, f + f".{game}")
            for _ in range(12):
                for _ in range(rnd.randint(0, 3)):  # here
                    lists = mp.load(self.d)["lists"]
                    p = rnd.choice(lists) if lists else None
                    k, n = rnd.randint(0, 5), n + 1
                    keys = [mp.key(i) for i in p["items"]] if p else []
                    if k == 0 or not p:
                        self.make(f"M{n}", [f"s{n}"])
                    elif k == 1:
                        mp.add(self.d, p["id"], [f"s{n}"])
                    elif k == 2 and keys:
                        mp.remove(self.d, p["id"], [rnd.choice(keys)])
                    elif k == 3:
                        rnd.shuffle(keys)
                        mp.move(self.d, p["id"], keys)
                    elif k == 4:
                        mp.usb(self.d, p["id"], rnd.random() < .5)
                    elif rnd.random() < .4:
                        mp.delete(self.d, p["id"])
                for _ in range(rnd.randint(0, 3)):  # the phone
                    p = rnd.choice(self.c.lists) if self.c.lists else None
                    k, n = rnd.randint(0, 4), n + 1
                    if k == 0 or not p:
                        self.c.make(f"{n:06x}", f"P{n}", [f"s{n}"])
                    elif k == 1:
                        self.c.set(p["id"], items=p["items"] + [f"s{n}"])
                    elif k == 2:
                        self.c.set(p["id"], items=rnd.sample(p["items"], len(p["items"])))
                    elif k == 3:
                        self.c.set(p["id"], name=f"R{n}")
                    elif rnd.random() < .4:
                        self.c.delete(p["id"])
                self.run_()
                self.assertEqual([listsync.wire(p)["usb"] for p in mp.load(self.d)["lists"]], [p["usb"] for p in self.c.lists])
                self.assertEqual(self.there(), self.here())
                self.run_()
                self.assertEqual(self.c.asked, [])


class Home(Temp):
    """The phone's changes made here (listsync.apply), as listops.js makes them in the cloud."""
    CASES = [
        [{"op": "create", "list": "aaaaaa01", "name": "Set", "items": ["1", "2", "3"]}],
        [{"op": "create", "list": "aaaaaa02", "name": "set", "usb": False, "items": ["1", {"url": "u1", "title": "T"}, "1"]}],
        [{"op": "add", "list": "aaaaaa01", "items": ["3", "4", {"rel": "5"}]}],
        [{"op": "move", "list": "aaaaaa01", "keys": ["4"], "after": "", "at": 0}],
        [{"op": "move", "list": "aaaaaa01", "keys": ["1"], "after": "3", "at": 2}],
        [{"op": "move", "list": "aaaaaa01", "keys": ["2"], "after": "gone", "at": 3}],
        [{"op": "move", "list": "aaaaaa01", "keys": ["nope"], "after": "3"}],
        [{"op": "remove", "list": "aaaaaa01", "keys": ["3", "zzz"]}],
        [{"op": "rename", "list": "aaaaaa01", "name": "SET (2)"}],
        [{"op": "rename", "list": "aaaaaa01", "name": "  "}],
        [{"op": "usb", "list": "aaaaaa01", "on": False}],
        [{"op": "usb", "list": "aaaaaa02", "on": True}],
        [{"op": "add", "list": "bbbbbb09", "items": ["1"]}],
        [{"op": "delete", "list": "aaaaaa02"}],
        [{"op": "delete", "list": "aaaaaa02"}],
        [{"op": "delete", "list": "aaaaaa01", "t": 5}],
    ]

    @unittest.skipUnless(NODE, "node")
    def test_the_same_as_the_cloud_makes_them(self):
        ops, now = [], time.time() - 100
        for n, (op,) in enumerate(self.CASES):
            ops.append({"id": f"o{n}", "t": now + n, **op})
        js = f"""import {{listOp, listKey}} from {json.dumps('file://' + os.path.join(HERE, 'cloud/src/listops.js'))};
        const lists = [], gone = {{}}, out = [];
        for (const op of {json.dumps(ops)}) {{ const r = listOp(lists, gone, op, {now + 90});
          out.push([r.no || '', lists.map(p => [p.id, p.name, p.usb, p.items.map(listKey)])]); }}
        console.log(JSON.stringify(out));"""
        want = json.loads(subprocess.run([NODE, "--input-type=module", "-e", js], capture_output=True, text=True, check=True).stdout)
        for op, (no, lists) in zip(ops, want):
            done, nope, _ = listsync.apply(self.d, [op])
            self.assertEqual(done, [op["id"]])
            self.assertEqual(nope[0]["no"] if nope else "", no, op)
            got = [[p["id"], p["name"], p["usb"], list(map(listsync.wkey, p["items"]))] for p in listsync.look(self.d)["lists"]]
            self.assertEqual(got, lists, op)

    def test_sent_twice_counts_once(self):
        op = {"id": "x1", "op": "create", "list": "aaaaaa01", "name": "A", "t": time.time()}
        self.assertEqual(listsync.apply(self.d, [op])[2], True)
        v = listsync.look(self.d)["v"]
        mp.delete(self.d, "aaaaaa01")
        self.assertEqual(listsync.apply(self.d, [op]), (["x1"], [], False))
        self.assertEqual(listsync.look(self.d)["lists"], [])
        self.assertNotEqual(listsync.look(self.d)["v"], v)

    def lists(self):
        return [(p["name"], list(map(listsync.wkey, p["items"]))) for p in listsync.look(self.d)["lists"]]

    def test_a_file_that_cant_be_read_is_never_an_answer(self):
        """Not no playlists (the phone would drop its own), not a change made: it is sent again once the file is back."""
        a = self.make("Set", ["1", "2"])
        path = os.path.join(self.d, mp.FILE)
        with open(path, encoding="utf-8") as f:
            good = f.read()
        ops = [{"id": "d1", "op": "add", "list": a, "items": ["3"], "t": time.time() + 1},
               {"id": "d2", "op": "delete", "list": a, "t": time.time() + 1}]
        with open(path, "w", encoding="utf-8") as f:
            f.write(good[:-9])
        self.assertRaises(mp.Damaged, listsync.look, self.d)
        for op in ops:
            with self.assertRaises(mp.Damaged) as e:
                listsync.apply(self.d, [op], phone="a")
            self.assertIs(e.exception.changed, False)
        with open(path, "w", encoding="utf-8") as f:
            f.write(good)
        self.assertEqual(listsync.apply(self.d, ops[:1], phone="a"), (["d1"], [], True))
        self.assertEqual(self.lists(), [("Set", ["1", "2", "3"])])
        self.assertEqual(listsync.apply(self.d, ops, phone="a"), (["d1", "d2"], [], True))
        self.assertEqual(self.lists(), [])

    def test_one_that_cant_be_saved_is_sent_again_and_those_before_it_count_once(self):
        a = self.make("Set", ["1", "2", "3"])
        ops = [{"id": "f1", "op": "move", "list": a, "keys": ["1"], "after": "3", "at": 2},
               {"id": "f2", "op": "move", "list": a, "keys": ["2"], "after": "1", "at": 2},
               {"id": "f3", "op": "delete", "list": a, "t": time.time() + 1}]
        save, left = mp._save, [1]

        def full(d, v):
            left[0] -= 1
            if left[0] < 0:
                raise mp.Refused("Your playlists couldn't be saved, so nothing was changed. Try again.")
            save(d, v)
        for n in (1, 1, 0):  # (one fits, then one more, then none: the delete)
            left[0] = n
            with mock.patch.object(mp, "_save", full), self.assertRaises(mp.Refused) as e:
                listsync.apply(self.d, ops, phone="a")
            self.assertEqual(e.exception.changed, bool(n))
        self.assertEqual(self.lists(), [("Set", ["3", "1", "2"])])
        self.assertEqual(listsync.apply(self.d, ops, phone="a"), (["f1", "f2", "f3"], [], True))
        self.assertEqual(self.lists(), [])

    def test_sent_again_after_a_restart_or_another_phones_hundreds_counts_once(self):
        a = self.make("Set", [str(i) for i in range(30)])
        n = [0]

        def moves(count):
            out = []
            for _ in range(count):
                n[0] += 1
                out.append({"id": f"m{n[0]}", "op": "move", "list": a, "keys": [str(n[0] * 7 % 30)], "after": str(n[0] * 7 % 30 - 1), "at": 0})
            return out
        mine = moves(200)
        listsync.apply(self.d, mine, phone="a")
        for _ in range(3):
            listsync.apply(self.d, moves(200), phone="b")
        want = self.lists()
        for _ in range(2):
            self.assertEqual(listsync.apply(self.d, mine, phone="a"), ([o["id"] for o in mine], [], False))
            self.assertEqual(self.lists(), want)
            listsync._made.clear()  # (The Crate closed and opened again)
        for i in range(12):
            listsync.apply(self.d, moves(1), phone=f"p{i}")
        with open(os.path.join(self.d, listsync.MADE), encoding="utf-8") as f:
            self.assertEqual([len(ids) for ids in json.load(f).values()], [1] * 10)
        listsync._made.clear()
        with open(os.path.join(self.d, listsync.MADE), "w", encoding="utf-8") as f:
            f.write('{"a": [')  # (cut short: as none, and written anew)
        self.assertTrue(listsync.apply(self.d, moves(1), phone="a")[2])

    def test_what_is_no_change_at_all_holds_up_none(self):
        a = self.make("Set", ["1"])
        done, no, _ = listsync.apply(self.d, [{"id": "n1", "op": "remove", "list": a, "keys": 5},
                                              {"id": "n2", "op": "add", "list": a, "items": ["2"]}])
        self.assertEqual((done, [(x["id"], x["no"]) for x in no]), (["n1", "n2"], [("n1", "bad")]))
        self.assertEqual(self.lists(), [("Set", ["1", "2"])])

    def test_one_a_smartlist_goes_by_stays_and_says_so(self):
        a = self.make("Set", ["1"])
        with mock.patch.object(mp, "delete", side_effect=mp.InUse("“House” goes by it.")):
            self.assertEqual(listsync.apply(self.d, [{"id": "u1", "op": "delete", "list": a, "t": time.time() + 1}]),
                             (["u1"], [{"id": "u1", "no": "used", "name": "“House” goes by it."}], False))

    def test_a_smartlist_is_only_looked_at(self):
        with mp._edit(self.d) as v:
            v["lists"].append({"id": "5a5a5a5a5a", "name": "House", "items": [], "made": 1, "rules": {"all": []}})
        _, no, _ = listsync.apply(self.d, [{"id": "s1", "op": "add", "list": "5a5a5a5a5a", "items": ["1"]},
                                           {"id": "s2", "op": "delete", "list": "5a5a5a5a5a"},
                                           {"id": "s3", "op": "usb", "list": "5a5a5a5a5a", "on": False}])
        self.assertEqual([(x["id"], x["no"]) for x in no], [("s1", "smart"), ("s2", "smart")])
        self.assertIs(mp.load(self.d)["lists"][0]["usb"], False)


class Stamp(Temp):
    def test_your_change_has_its_time_a_landing_has_none(self):
        a = self.make("A", ["a.wav"])
        t = mp.load(self.d)["lists"][0]["t"]
        with mock.patch.object(dj, "moves", return_value={"a.wav": "a.aiff"}):
            mp.fill(self.d, self.src, [{"rel": "a.aiff", "key": "a.aiff"}])
        p = mp.load(self.d)["lists"][0]
        self.assertEqual((mp.key(p["items"][0]), p["t"]), ("a.aiff", t))
        time.sleep(.01)
        mp.add(self.d, a, ["b.mp3"])
        self.assertGreater(mp.load(self.d)["lists"][0]["t"], t)

    def test_off_the_usb(self):
        a = self.make("A", ["a.mp3"])
        songs = [{"rel": "a.mp3"}]
        self.assertTrue(mp.view(self.d)[0]["usb"])
        self.assertTrue(mp.usb(self.d, a, False))
        self.assertFalse(mp.view(self.d)[0]["usb"])
        self.assertEqual(mp.deck(self.d, songs), [])
        self.assertEqual([n for _, n, _ in mp.deck(self.d, songs, remember=False, all=True)], ["A"])
        self.assertEqual(mp.on_usb(self.d), [])
        mp.usb(self.d, a, True)
        self.assertNotIn("usb", mp.load(self.d)["lists"][0])  # (on is the default: nothing kept)
        self.assertEqual(len(mp.deck(self.d, songs)), 1)
        self.assertIsNone(mp.usb(self.d, "nope", True))


if __name__ == "__main__":
    unittest.main()
