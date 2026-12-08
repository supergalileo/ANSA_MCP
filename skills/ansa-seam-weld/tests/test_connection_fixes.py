"""Offline tests for the 2026-12-09 connection-side fixes. No ANSA, no licence.

Three helpers were pulled out of the long `run()` bodies so they can be tested
with fake entities instead of faking a whole connection manager session:

  * seam_final.connections_without_fe - two parts but no FE is still a failure
  * seam_chunks.realize_chunks        - the FE representation is a parameter
  * shell_rep.cleanup_rigid           - drop unclaimed RBE2 / stunted RBE3,
                                       report (never delete) orphan properties

    python skills/ansa-seam-weld/tests/test_connection_fixes.py
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"


class E:
    """Fake ANSA entity."""

    def __init__(self, eid, values=None, nodes=None):
        self._id = eid
        self.values = values or {}
        self.nodes = nodes or []

    def get_entity_values(self, deck, fields):
        return {f: self.values.get(f) for f in fields}


class Connections:
    def __init__(self, fe_map=None):
        self.fe_map = fe_map or {}
        self.realized = []
        self.n = 0

    def GetFirstFeRep(self, conn):
        return self.fe_map.get(conn._id)

    def RealizeConnections(self, good, mapping):
        self.realized.append((list(good), dict(mapping)))
        self.n += len(good)
        return self.n


class Base:
    def __init__(self, rbe2=(), rbe3=(), props=(), elems=()):
        self.rbe2 = list(rbe2)
        self.rbe3 = list(rbe3)
        self.props = list(props)
        self.elems = list(elems)
        self.deleted = []

    def CollectEntities(self, deck, container, name):
        if container is not None:
            return getattr(container, "nodes", [])
        return {"RBE2": self.rbe2, "RBE3": self.rbe3,
                "PSHELL": self.props, "SHELL": self.elems,
                "SOLID": [], "CBAR": []}.get(name, [])

    def DeleteEntity(self, ents):
        self.deleted.extend(e._id for e in ents)
        return 1


class Constants:
    NASTRAN = 705


def load(name, **fakes):
    path = SCRIPTS / (name + ".py")
    ns = {"__name__": name, "__file__": str(path),
          "_SEAM_AUTORUN": False, "base": Base(),
          "connections": Connections(), "constants": Constants,
          "deck": Constants.NASTRAN, "PARAMS": {}}
    ns.update(fakes)
    sys.path.insert(0, str(SCRIPTS))
    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), ns)
    return ns


class TestSeamFinal(unittest.TestCase):
    def test_two_parts_without_fe_is_reported(self):
        conns = [E(10), E(11)]
        cx = Connections(fe_map={11: E(900)})
        ns = load("seam_final", connections=cx)
        got = ns["connections_without_fe"](conns)
        self.assertEqual([c._id for c in got], [10])

    def test_realized_connections_are_kept(self):
        cx = Connections(fe_map={10: E(900), 11: E(901)})
        ns = load("seam_final", connections=cx)
        self.assertEqual(ns["connections_without_fe"]([E(10), E(11)]), [])

    def test_exception_from_manager_is_not_fatal(self):
        class Boom:
            def GetFirstFeRep(self, conn):
                raise RuntimeError("manager gone")

        ns = load("seam_final", connections=Boom())
        self.assertEqual(len(ns["connections_without_fe"]([E(10)])), 1)

    def test_delete_no_fe_is_in_the_run_contract(self):
        src = (SCRIPTS / "seam_final.py").read_text(encoding="utf-8")
        self.assertIn('params.get("delete_no_fe")', src)
        self.assertIn('"n_conn_no_fe"', src)


class TestSeamChunks(unittest.TestCase):
    def test_default_is_rbe2(self):
        cx = Connections()
        base = Base(rbe2=[E(1)])
        ns = load("seam_chunks", connections=cx, base=base)
        report = {}
        ns["realize_chunks"]([E(10)], Constants.NASTRAN, {}, report)
        self.assertEqual(cx.realized[0][1], {"SeamLine_Type": "RBE2"})
        self.assertEqual(report["fe_type"], "RBE2")

    def test_quad_representation_is_honoured(self):
        cx = Connections()
        ns = load("seam_chunks", connections=cx)
        report = {}
        ns["realize_chunks"]([E(10), E(11)], Constants.NASTRAN,
                             {"fe_type": "OVERLAP-SHELL"}, report)
        self.assertEqual(cx.realized[0][1], {"SeamLine_Type": "OVERLAP-SHELL"})
        self.assertEqual(report["fe_type"], "OVERLAP-SHELL")
        self.assertEqual(report["realized"], 2)

    def test_rbe2_count_delta_is_reported(self):
        cx = Connections()
        base = Base(rbe2=[E(1), E(2)])
        ns = load("seam_chunks", connections=cx, base=base)
        report = {}
        ns["realize_chunks"]([E(10)], Constants.NASTRAN, {}, report)
        self.assertEqual(report["rbe2_added"], 0)


class TestShellRep(unittest.TestCase):
    def test_unclaimed_rbe2_and_short_rbe3_are_deleted(self):
        owned = E(101)
        cx = Connections(fe_map={10: owned})
        rbe2 = [E(101), E(102), E(103)]
        rbe3 = [E(201, nodes=[E(1)]), E(202, nodes=[E(1), E(2), E(3)])]
        props = [E(1), E(2)]
        elems = [E(1, values={"PID": 1})]
        base = Base(rbe2=rbe2, rbe3=rbe3, props=props, elems=elems)
        ns = load("shell_rep", connections=cx, base=base)
        degenerate, orphan = ns["cleanup_rigid"]([E(10), E(11)], Constants.NASTRAN)
        self.assertEqual(degenerate, {"RBE2": 2, "RBE3": 1})
        self.assertEqual(sorted(base.deleted), [102, 103, 201])
        self.assertEqual(orphan, [2])

    def test_owned_rbe2_survives_and_orphan_props_are_not_deleted(self):
        cx = Connections(fe_map={10: E(101)})
        base = Base(rbe2=[E(101)], props=[E(1), E(2)],
                    elems=[E(1, values={"PID": 1})])
        ns = load("shell_rep", connections=cx, base=base)
        degenerate, orphan = ns["cleanup_rigid"]([E(10)], Constants.NASTRAN)
        self.assertEqual(degenerate, {})
        self.assertEqual(base.deleted, [])
        self.assertEqual(orphan, [2])

    def test_report_carries_both_fields(self):
        src = (SCRIPTS / "shell_rep.py").read_text(encoding="utf-8")
        self.assertIn('"degenerate_removed"', src)
        self.assertIn('"orphan_properties"', src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
