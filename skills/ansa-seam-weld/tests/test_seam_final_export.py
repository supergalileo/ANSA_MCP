"""Offline tests for `seam_final.py` - the deck export and its read-back.

The stage used to promise "writes the deck" in its docstring while `run()` only
wrote `probe_xml` / `out_json`, so every case had to patch `base.OutputNastran`
in by hand. These tests pin the export down: a `nas` key must produce a file, and
the file must prove it carries the welds.

Nothing here launches ANSA or needs a licence: `base`, `connections` and
`constants` are faked, and the script is exec'd with `_SEAM_AUTORUN = False` so
loading it does not demand `PARAMS`.

    python skills/ansa-seam-weld/tests/test_seam_final_export.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "seam_final.py"

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  ok   " + name)
    else:
        FAIL += 1
        print("  FAIL " + name + (("  -- " + detail) if detail else ""))


DECK = """\
$ ANSA-written small-field deck
GRID           1              0.0     0.0     0.0
GRID           2              1.0     0.0     0.0
GRID           3              2.0     0.0     0.0
CQUAD4         1       1       1       2       3       3
RBE2          10        1     123456
+             1       2
RBE2          11        1     123456
+             2       3
RBE2          12        1     123456
+             1       3
"""

PROBE = """\
<connections>
  <connection_group>
    <connected_to><pid>1</pid><pid>2</pid></connected_to>
    <connection_1d><id>10</id></connection_1d>
  </connection_group>
  <connection_group>
    <connected_to><pid>3</pid></connected_to>
    <connection_1d><id>11</id></connection_1d>
  </connection_group>
</connections>
"""


class FakeEntity:
    def __init__(self, eid, nodes=2, value=None):
        self._id = eid
        self._nodes = nodes
        self._value = value

    def get_entity_values(self, deck, fields):
        if list(fields) == ["No.of.Nodes"]:
            return {"No.of.Nodes": self._nodes}
        if self._value is not None and list(fields) == ["GN"]:
            return {"GN": self._value}
        return {}


class FakeGrid:
    def __init__(self, gid):
        self._id = gid


class FakeBase:
    """Minimal stand-in for the ANSA `base` module."""

    def __init__(self, deck_text=DECK, rc=1):
        self.deck_text = deck_text
        self.rc = rc
        self.exported = []
        self.deleted = []

    def CollectEntities(self, deck, mbcontainer, name):
        if name == "SeamLine_Type":
            return [FakeEntity(10), FakeEntity(11)]
        if name == "RBE2":
            return [FakeEntity(10, 2, FakeGrid(1)), FakeEntity(11, 2, FakeGrid(2)),
                    FakeEntity(12, 2, FakeGrid(3))]
        if name == "GRID":
            return [FakeGrid(1), FakeGrid(2), FakeGrid(3)]
        return []

    def DeleteEntity(self, ents):
        self.deleted.extend(e._id for e in ents)
        return 1

    def OutputNastran(self, filename):
        self.exported.append(str(filename))
        if self.deck_text is not None:
            Path(filename).write_text(self.deck_text, encoding="utf-8")
        return self.rc


class FakeConnections:
    def OutputConnections(self, conns, fmt, path):
        Path(path).write_text(PROBE, encoding="utf-8")
        return 1


class FakeConstants:
    NASTRAN = 705


def load(base_obj):
    """Exec the script with fakes in globals; autorun stays off."""
    src = SCRIPT.read_text(encoding="utf-8")
    ns = {
        "_SEAM_AUTORUN": False,
        "base": base_obj,
        "connections": FakeConnections(),
        "constants": FakeConstants,
    }
    exec(compile(src, str(SCRIPT), "exec"), ns)  # noqa: S102 - the point of the test
    return ns


def params(tmp, **extra):
    p = {"probe_xml": str(tmp / "probe.xml")}
    p.update(extra)
    return p


def test_count_cards():
    """Card counting must ignore continuation lines and accept large field."""
    with tempfile.TemporaryDirectory() as td:
        ns = load(FakeBase())
        deck = Path(td) / "a.nas"
        deck.write_text(DECK, encoding="utf-8")
        got = ns["_count_cards"](str(deck))
        check("counts RBE2 across continuation lines", got["RBE2"] == 3, str(got))
        check("counts GRID", got["GRID"] == 3, str(got))

        large = Path(td) / "b.nas"
        large.write_text("GRID*          1      0.0     0.0     0.0\n"
                         "GRID           2      1.0     0.0     0.0\n", encoding="utf-8")
        got = ns["_count_cards"](str(large))
        check("large-field GRID* counted as GRID", got["GRID"] == 2, str(got))


def test_export_ok():
    """A good deck is written, counted and reported."""
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        fake = FakeBase()
        ns = load(fake)
        report = ns["run"](params(tmp, nas=str(tmp / "out" / "weld.nas")))
        out = tmp / "out" / "weld.nas"
        check("deck file exists", out.is_file())
        check("OutputNastran received the path", fake.exported == [str(out)],
              str(fake.exported))
        check("report records the path", report.get("nas") == str(out))
        check("report records bytes > 0", report.get("export_bytes", 0) > 0)
        check("read-back sees every RBE2", report.get("deck_RBE2") == 3,
              str(report.get("deck_RBE2")))
        check("read-back sees the grids", report.get("deck_GRID") == 3,
              str(report.get("deck_GRID")))


def test_export_short_deck():
    """Fewer RBE2 in the deck than in the model is a hard failure."""
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        short = "$ nothing but nodes\nGRID 1 0.0 0.0 0.0\n"
        ns = load(FakeBase(deck_text=short))
        err = ""
        try:
            ns["run"](params(tmp, nas=str(tmp / "weld.nas")))
        except RuntimeError as exc:
            err = str(exc)
        check("short deck raises", err.startswith("MCP_VERIFY_FAILED:"), err)
        check("message names the counts", "0 RBE2" in err, err)


def test_export_empty():
    """A zero-byte export (rc=1 but no file contents) must not pass silently."""
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        ns = load(FakeBase(deck_text=""))
        err = ""
        try:
            ns["run"](params(tmp, nas=str(tmp / "weld.nas")))
        except RuntimeError as exc:
            err = str(exc)
        check("empty deck raises", err.startswith("MCP_VERIFY_FAILED:"), err)


def test_no_nas():
    """Without `nas` no deck is written - the report stays report-only."""
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        fake = FakeBase()
        ns = load(fake)
        report = ns["run"](params(tmp, out_json=str(tmp / "r.json")))
        check("no export attempted", fake.exported == [], str(fake.exported))
        check("no nas in report", "nas" not in report, str(sorted(report)))
        check("out_json still written", (tmp / "r.json").is_file())
        data = json.loads((tmp / "r.json").read_text(encoding="utf-8"))
        check("out_json carries the counts", data.get("RBE2_with_two_nodes") == 3,
              str(data.get("RBE2_with_two_nodes")))


def test_delete_unused():
    """The unused connection is dropped before the deck is counted."""
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        fake = FakeBase()
        ns = load(fake)
        report = ns["run"](params(tmp, delete_unused=True, nas=str(tmp / "w.nas")))
        check("unused connection deleted", fake.deleted == [11], str(fake.deleted))
        check("report counts two parts", report.get("n_conn_two_parts") == 1,
              str(report.get("n_conn_two_parts")))
        check("deck still exported after delete", (tmp / "w.nas").is_file())


def main():
    try:
        test_count_cards()
        test_export_ok()
        test_export_short_deck()
        test_export_empty()
        test_no_nas()
        test_delete_unused()
    except Exception as exc:  # noqa: BLE001
        print("  FAIL unexpected: %r" % (exc,))
        global FAIL
        FAIL += 1
    print("\n%d passed, %d failed" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
