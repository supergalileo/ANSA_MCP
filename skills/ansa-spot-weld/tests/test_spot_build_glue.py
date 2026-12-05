"""Glue tests for spot_build.py - the descending attach, no ANSA, no license.

    python skills/ansa-spot-weld/tests/test_spot_build_glue.py

`spot_build.py` normally runs inside ANSA, so this test exec's the real file with
fake `base` / `constants` / `connections` / `session` modules. The fake connection
manager enforces *exactly n* parts, which is what ANSA does, and writes the same
`connection_group` XML that `_pids_by_conn` parses. That makes the layer-count
logic - the part that decides a 3T weld from a 2T one - testable offline.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")


class Entity:
    def __init__(self, eid, far=False):
        self._id = eid
        self.pids = set()
        self.far = far          # one more plate comes into range at a wider search


class FakeConstants:
    NASTRAN = 1


class FakeSession:
    def New(self, *a, **kw):
        return True


class FakeBase:
    def __init__(self):
        self.cards = {}

    def SetEntityCardValues(self, deck, ent, values):
        self.cards[ent._id] = values
        return True

    def InputNastran(self, path):
        return 1

    def CollectEntities(self, deck, parent, kind):
        return []


class FakeConnections:
    """A connection manager that attaches n parts only when the spot has n."""

    def __init__(self, truth):
        self.truth = dict(truth)
        self.defaults = {}
        self.calls = []

    def CreateConnectionPoint(self, kind, pos, cid, conn):
        eid = 100000 + len(self.calls)
        self.calls.append({"kind": kind, "pos": pos})
        return Entity(eid)

    def AutoSetConnectivityInConnections(self, conns, **kw):
        n = int(kw["find_exactly"])
        self.calls.append({"find_exactly": n, "distance": kw["search_distance"],
                           "conns": len(conns)})
        far = float(kw["search_distance"]) >= 7.9
        for c in conns:
            avail = self.truth.get(c._id, 0) + (1 if (far and getattr(c, "far", False)) else 0)
            c.pids = set(range(1, n + 1)) if avail == n else set()
        return None

    def OutputConnections(self, conns, fmt, path):
        root = ET.Element("xml_connection_file")
        for c in conns:
            g = ET.SubElement(root, "connection_group")
            ct = ET.SubElement(g, "connected_to")
            for p in sorted(c.pids):
                ET.SubElement(ct, "pid").text = str(p)
            lst = ET.SubElement(g, "connection_list")
            c0 = ET.SubElement(lst, "connection_0d")
            ET.SubElement(c0, "id").text = str(c._id)
        ET.ElementTree(root).write(path, encoding="utf-8")
        return 1

    def SetDefault(self, pair):
        self.defaults[pair[0]] = pair[1]
        return True

    def RealizeConnections(self, conns, params):
        return len([c for c in conns if c.pids])

    def GetFirstFeRep(self, c):
        return bool(c.pids)


def load(fake_conn, params=None, autorun=False):
    ns = {"base": FakeBase(), "constants": FakeConstants(),
          "connections": fake_conn, "session": FakeSession(),
          "PARAMS": params or {}, "__name__": "spot_build"}
    if not autorun:
        ns["_SPOT_AUTORUN"] = False
    with open(os.path.join(SCRIPTS, "spot_build.py"), encoding="utf-8") as fh:
        exec(compile(fh.read(), "spot_build.py", "exec"), ns)
    return ns


def make_pairs(ns, truths):
    """[(spot dict, entity)] with the true plate count hidden in the fake."""
    conn = ns["connections"]
    pairs = []
    for i, n in enumerate(truths):
        e = Entity(100000 + i)
        conn.truth[e._id] = n
        pairs.append(({"id": i, "center": [0, 0, 0], "audit_n": n,
                       "dia": 8.0, "plates": [], "source": "x"}, e))
    return pairs


class TestDescendingAttach(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.xml = os.path.join(self.dir, "conns.xml")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir)

    def params(self, **kw):
        p = {"probe_xml": self.xml, "distance": 5.0, "n_max": 5, "retry_distance": 0}
        p.update(kw)
        return p

    def test_each_spot_takes_its_own_layer_count(self):
        conn = FakeConnections({})
        ns = load(conn)
        pairs = make_pairs(ns, [2, 3, 4])
        kept, left, log = ns["measure_and_attach"](pairs, self.params())
        self.assertEqual(sorted(s["ansa_n"] for s, _ in kept), [2, 3, 4])
        self.assertEqual(left, [])
        # 5 and 4 and 3 and 2 were all tried, because 4 and 3 still had candidates
        self.assertEqual([r["find_exactly"] for r in log], [5, 4, 3, 2])

    def test_four_plate_spot_is_not_forced_into_three(self):
        conn = FakeConnections({})
        ns = load(conn)
        pairs = make_pairs(ns, [4])
        kept, left, _ = ns["measure_and_attach"](pairs, self.params())
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0][0]["ansa_n"], 4)

    def test_single_plate_spot_is_left_over_not_welded(self):
        conn = FakeConnections({})
        ns = load(conn)
        pairs = make_pairs(ns, [1, 3])
        kept, left, _ = ns["measure_and_attach"](pairs, self.params())
        self.assertEqual(len(kept), 1)
        self.assertEqual(len(left), 1)
        self.assertEqual(left[0][0]["audit_n"], 1)

    def test_pids_are_recorded_per_spot(self):
        conn = FakeConnections({})
        ns = load(conn)
        pairs = make_pairs(ns, [3])
        kept, _, _ = ns["measure_and_attach"](pairs, self.params())
        self.assertEqual(kept[0][0]["plates_pid"], ["1", "2", "3"])

    def test_retry_uses_the_second_distance_only_when_asked(self):
        conn = FakeConnections({})
        ns = load(conn)
        pairs = make_pairs(ns, [1])
        pairs[0][0]["audit_n"] = 2          # audit saw a second plate
        pairs[0][1].far = True              # it only comes into range at 8 mm
        kept, left, log = ns["measure_and_attach"](
            pairs, self.params(retry_distance=8.0))
        retries = [r for r in log if r.get("retry")]
        self.assertTrue(retries, log)
        self.assertTrue(all(r["distance"] == 8.0 for r in retries))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0][0]["distance_used"], 8.0)
        self.assertEqual(left, [])

    def test_no_retry_without_second_distance(self):
        conn = FakeConnections({})
        ns = load(conn)
        pairs = make_pairs(ns, [1])
        pairs[0][0]["audit_n"] = 2
        pairs[0][1].far = True
        _, left, log = ns["measure_and_attach"](pairs, self.params(retry_distance=0))
        self.assertEqual([r for r in log if r.get("retry")], [])
        self.assertEqual(len(left), 1)


class TestDiameter(unittest.TestCase):
    def setUp(self):
        self.base = FakeBase()
        conn = FakeConnections({})
        self.ns = load(conn, params={"nas_dir": "x", "spots_json": "y",
                                     "probe_xml": "z"}, autorun=False)
        self.ns["base"] = self.base

    def spots(self):
        return [{"id": 1, "center": [0, 0, 0], "dia": 8.0, "audit_n": 2},
                {"id": 2, "center": [1, 0, 0], "dia": 6.0, "audit_n": 3},
                {"id": 3, "center": [2, 0, 0], "dia": None, "audit_n": 2}]

    def test_default_wins_over_the_cad_block_size(self):
        # the library stores 8 mm blocks; the design nugget is what we say it is
        pairs, _ = self.ns["make_points"](self.spots(), 6.0)
        self.assertEqual([s["dia_used"] for s, _ in pairs], [6.0, 6.0, 6.0])
        self.assertEqual(pairs[0][0]["dia_source"], "default")

    def test_measured_option_takes_the_cad_size(self):
        pairs, _ = self.ns["make_points"](self.spots(), 6.0, use_measured=True)
        self.assertEqual([s["dia_used"] for s, _ in pairs], [8.0, 6.0, 6.0])
        self.assertEqual(pairs[0][0]["dia_source"], "cad")

    def test_card_receives_the_diameter(self):
        pairs, _ = self.ns["make_points"](self.spots(), 6.0)
        self.assertEqual(self.base.cards[pairs[0][1]._id], {"D": 6.0})


class TestParamsGuard(unittest.TestCase):
    def test_empty_params_refuses_with_precondition(self):
        with self.assertRaises(RuntimeError) as ctx:
            load(FakeConnections({}), params={}, autorun=True)
        self.assertIn("MCP_PRECONDITION", str(ctx.exception))

    def test_missing_key_is_named(self):
        with self.assertRaises(RuntimeError) as ctx:
            load(FakeConnections({}), params={"nas_dir": "x"}, autorun=True)
        self.assertIn("spots_json", str(ctx.exception))

    def test_autorun_off_leaves_the_module_quiet(self):
        ns = load(FakeConnections({}), params={}, autorun=False)
        self.assertIsNone(ns["RESULT"])


class MatEntity:
    def __init__(self, eid, name=""):
        self._id = eid
        self._name = name
        self.values = {}


class FakeMatBase:
    """Just enough of `base` to create/assign a material and patch a deck."""

    def __init__(self, existing=()):
        self.mats = [MatEntity(i, n) for i, n in existing]
        self.solids = []
        self.next_id = 900

    def CollectEntities(self, deck, parent, kind):
        if kind == "__MATERIALS__":
            return list(self.mats)
        if kind == "PSOLID":
            return list(self.solids)
        return []

    def CreateEntity(self, deck, kind):
        if kind != "MAT1":
            return None
        m = MatEntity(self.next_id)
        self.next_id += 1
        self.mats.append(m)
        return m

    def SetEntityCardValues(self, deck, ent, values):
        if "Name" in values:
            ent._name = values["Name"]
        for k, v in values.items():
            if k != "Name":
                ent.values[k] = v
        return True

    def GetEntityCardValues(self, deck, ent, labels):
        out = {}
        for k in labels:
            if k == "Name":
                out[k] = ent._name
            elif k in ent.values:
                out[k] = ent.values[k]
        return out


class SolidProp:
    def __init__(self, eid):
        self._id = eid
        self.values = {}


class TestWeldMaterial(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.base = FakeMatBase(existing=[(1, "Default MAT1 Material")])
        conn = FakeConnections({})
        self.ns = load(conn, params={"nas_dir": "x", "spots_json": "y",
                                     "probe_xml": "z"}, autorun=False)
        self.ns["base"] = self.base

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir)

    def test_steel_material_is_created_and_wired(self):
        prop = SolidProp(440)
        self.base.solids = [prop]
        r = self.ns["apply_weld_material"](self.ns["STEEL"], before_ids={439})
        self.assertEqual(r["weld_psolid"], 1)
        self.assertTrue(r["created"])
        self.assertEqual(prop.values["MID"], r["material_id"])
        self.assertEqual(r["values"]["E"], 210000.0)

    def test_existing_steel_is_reused(self):
        self.base.mats.append(MatEntity(77, "steel"))
        self.base.solids = [SolidProp(500)]
        r = self.ns["apply_weld_material"](self.ns["STEEL"], before_ids=set())
        self.assertFalse(r["created"])
        self.assertEqual(r["material_id"], 77)

    def test_deck_patch_writes_steel_not_model_values(self):
        deck = os.path.join(self.dir, "d.nas")
        with open(deck, "w", encoding="utf-8") as fh:
            fh.write("MAT1           1 500000.             0.49  2.7-9\n")
            fh.write("PSOLID       440     383                                SMECH\n")
            fh.write("ENDDATA\n")
        out = self.ns["patch_weld_materials"](deck, self.ns["STEEL"])
        self.assertEqual(out["appended"][0]["mid"], 383)
        with open(deck, encoding="utf-8") as fh:
            text = fh.read()
        line = [l for l in text.splitlines() if l.startswith("MAT1") and l[8:16].strip() == "383"][0]
        self.assertIn("210000", line)
        self.assertIn("7.85-9", line)
        self.assertLessEqual(len(line), 48)

    def test_existing_mid_is_never_rewritten(self):
        deck = os.path.join(self.dir, "d2.nas")
        with open(deck, "w", encoding="utf-8") as fh:
            fh.write("MAT1           1 500000.             0.49  2.7-9\n")
            fh.write("PSOLID       440       1                                SMECH\n")
            fh.write("ENDDATA\n")
        out = self.ns["patch_weld_materials"](deck, self.ns["STEEL"])
        self.assertEqual(out["appended"], [])
        with open(deck, encoding="utf-8") as fh:
            self.assertIn("500000", fh.read())


class FeEntity:
    def __init__(self, eid, kind, part_id):
        self._id = eid
        self.kind = kind
        self.part_id = part_id
        self.values = {}


class PartEntity:
    def __init__(self, eid, name):
        self._id = eid
        self._name = name


class GroupBase(FakeMatBase):
    """Fake base that can create parts/properties and move elements between them."""

    def __init__(self, solids=(), rbe3=(), rbe2=(), existing=()):
        FakeMatBase.__init__(self, existing=existing)
        self.solids = list(solids)
        self.rbe3 = list(rbe3)
        self.rbe2 = list(rbe2)
        self.parts = {}
        self.members = {}
        self.deleted = []
        self.part_next = 900

    def CollectEntities(self, deck, parent, kind):
        if kind == "SOLID":
            return list(self.solids)
        if kind == "RBE3":
            return list(self.rbe3)
        if kind == "RBE2":
            return list(self.rbe2)
        if kind == "PSOLID":
            return list(self.solids_props()) if hasattr(self, "solids_props") else []
        if parent is not None and hasattr(parent, "_id"):
            return [e for e in self.members.get(parent._id, ()) if e.kind == kind]
        return FakeMatBase.CollectEntities(self, deck, parent, kind)

    def CreateEntity(self, deck, kind, values=None):
        values = values or {}
        if kind == "ANSAPART":
            self.part_next += 1
            p = PartEntity(self.part_next, values.get("Name", ""))
            self.parts[p._id] = p
            self.members[p._id] = []
            return p
        if kind == "PSOLID":
            self.next_id += 1
            prop = PartEntity(self.next_id, values.get("Name", ""))
            prop.values = {}
            self.__dict__.setdefault("props", []).append(prop)
            return prop
        return FakeMatBase.CreateEntity(self, deck, kind)

    def GetEntityPart(self, el):
        return self.parts.get(el.part_id)

    def AddToModelContainer(self, container, entities, **kw):
        for el in entities:
            self.members.setdefault(container._id, []).append(el)
            self.members[el.part_id] = [x for x in self.members.get(el.part_id, ())
                                        if x is not el]
            el.part_id = container._id
        return None

    def DeleteEntity(self, ent):
        self.deleted.append(ent._id)
        return True


class TestGroupByLayer(unittest.TestCase):
    def build(self, solids_per_conn, rbe3_per_conn, rbe2_per_conn=None):
        rbe2_per_conn = rbe2_per_conn or {}
        solids, rbe3, rbe2s = [], [], []
        eid = 5000
        for conn, n in solids_per_conn.items():
            for _ in range(n):
                solids.append(FeEntity(eid, "SOLID", conn))
                eid += 1
        for conn, n in rbe3_per_conn.items():
            for _ in range(n):
                rbe3.append(FeEntity(eid, "RBE3", conn))
                eid += 1
        eid2 = 8000
        for conn, n in rbe2_per_conn.items():
            for _ in range(n):
                rbe2s.append(FeEntity(eid2, "RBE2", conn))
                eid2 += 1
        base = GroupBase(solids=solids, rbe3=rbe3, rbe2=rbe2s, existing=[(1, "stale")])
        # ANSA gives every realised spot a CNCTN_PSW part whose id is the conn id
        for conn in set(solids_per_conn) | set(rbe3_per_conn) | set(rbe2_per_conn):
            base.parts[conn] = PartEntity(conn, "CNCTN_PSW")
        ns = load(FakeConnections({}), params={"nas_dir": "x", "spots_json": "y",
                                               "probe_xml": "z"}, autorun=False)
        ns["base"] = base
        return ns, base, solids

    def kept(self, entries):
        return [({"ansa_n": n, "conn_id": conn, "center": [0, 0, 0]}, None)
                for conn, n in entries.items()]

    def test_one_property_and_part_per_layer(self):
        # conn 100 -> 2T (1 brick), conn 101 -> 3T (2 bricks)
        ns, base, solids = self.build({100: 1, 101: 2}, {100: 2, 101: 3})
        r = ns["group_by_layer"](self.kept({100: 2, 101: 3}),
                                 {"group_parts": True, "group_prefix": "SPOT_WELD"},
                                 ns["STEEL"])
        self.assertEqual(sorted(r["groups"]), ["2T", "3T"])
        self.assertEqual(r["groups"]["2T"]["bricks"], 1)
        self.assertEqual(r["groups"]["3T"]["bricks"], 2)
        self.assertEqual(r["brick_count_mismatch_total"], 0)
        # the 3T brick was re-pointed at the 3T property
        self.assertEqual(solids[1].values["PID"], r["groups"]["3T"]["psolid"])
        # and both bricks now sit in the 3T part
        part = r["groups"]["3T"]["part"]
        self.assertEqual(len([e for e in base.members[part] if e.kind == "SOLID"]), 2)

    def test_spot_without_elements_is_counted_not_invented(self):
        ns, base, _ = self.build({100: 1}, {100: 2})
        r = ns["group_by_layer"](self.kept({100: 2, 999: 2}),
                                 {"group_parts": True}, ns["STEEL"])
        self.assertEqual(r["spots_without_fe"], 1)
        self.assertEqual(r["groups"]["2T"]["spots"], 2)
        self.assertEqual(r["groups"]["2T"]["bricks"], 1)

    def test_wrong_brick_count_is_reported_not_hidden(self):
        ns, base, _ = self.build({100: 1}, {100: 2})   # 3T spot that got 1 brick
        r = ns["group_by_layer"](self.kept({100: 3}),
                                 {"group_parts": True}, ns["STEEL"])
        self.assertEqual(r["brick_count_mismatch_total"], 1)
        self.assertEqual(r["brick_count_mismatch"][0]["expected_bricks"], 2)
        self.assertEqual(r["brick_count_mismatch"][0]["found"], 1)

    def test_rbe2_fallback_spot_is_grouped_by_layer(self):
        # a 3T the ACM pattern refused: no brick, one RBE2, still belongs to SPOT_WELD_3T
        ns, base, _ = self.build({}, {}, {200: 1})
        r = ns["group_by_layer"](
            [({"ansa_n": 3, "conn_id": 200, "rep_used": "RBE2",
               "center": [0, 0, 0]}, None)],
            {"group_parts": True}, ns["STEEL"])
        g = r["groups"]["3T"]
        self.assertEqual((g["spots"], g["acm_spots"], g["rbe2_spots"]), (1, 0, 1))
        self.assertEqual((g["bricks"], g["rbe2"]), (0, 1))
        self.assertEqual(r["brick_count_mismatch_total"], 0)
        self.assertEqual(r["spots_without_fe"], 0)
        part = g["part"]
        self.assertEqual([e.kind for e in base.members[part]], ["RBE2"])

    def test_can_be_switched_off(self):
        ns, base, _ = self.build({100: 1}, {100: 2})
        r = ns["group_by_layer"](self.kept({100: 2}),
                                 {"group_parts": False}, ns["STEEL"])
        self.assertEqual(r, {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
