"""rackpost seed-inventory: a lab rack placed from collected node folders (c2g, 2025-08).
The inventory tree is built per test from text fixtures (real lldpcli / macinv / rack_summary
output captured on bang-rhythm); macinv itself is a fake returning those texts."""
import json, pathlib, subprocess, sys
import pytest
pytest.importorskip("flax_rack"); pytest.importorskip("openpyxl")
from flax_rack import seed_inventory as si
from flax_rack.geometry import parse_geometry
from flax_rack.orderdb import OrderDB
from tests.test_flax_rack_bom_import import _c2g

FIX = pathlib.Path(__file__).parent / "fixtures/rackpost"
LLDP = (FIX / "c2g-inventory/lldp-l22.txt").read_text()
SUMMARY = (FIX / "c2g-inventory/rack_summary.md").read_text()
MACINV = {"98039b7ecaf8": (FIX / "macinv-c2g-l22.txt").read_text(),
          "98039b752b08": (FIX / "macinv-c2g-r14.txt").read_text(),
          "98039bba5e8e": (FIX / "macinv-c2g-bc01a.txt").read_text()}


def _lldp(port, sysname="rabbit-c2g"):
    return LLDP.replace("Ethernet11/1", port, 1).replace("rabbit-c2g", sysname)


def _tree(tmp, nodes, summary=SUMMARY):
    """nodes: {name: (hostmac12, lldp_text|None)}; names sharing a mac share one dir."""
    inv = tmp / "inv"
    for name, (mac, lldp) in nodes.items():
        latest = inv / f"post-{mac}" / "latest"
        latest.mkdir(parents=True, exist_ok=True)
        if lldp is not None:
            (latest / "lldpcli-show-neigh.txt").write_text(lldp)
        (inv / name).symlink_to(f"post-{mac}/latest")
    (inv / "rack_summary.md").write_text(summary)
    return inv


def _fake_macinv(post_dir):
    return MACINV[pathlib.Path(post_dir).name.removeprefix("post-")]


@pytest.fixture
def rack(tmp_path):
    g = parse_geometry(_c2g()[0])
    db = OrderDB(tmp_path / "order.db"); db.init(g)
    return tmp_path, g, db


BASE = {"c2g-ou22l-compute": ("98039b7ecaf8", _lldp("Ethernet11/1")),
        "c2g-ou14r-bc": ("98039b752b08", _lldp("Ethernet28/2")),
        "c2g-ou01l-iom": ("98039bba5e8e", _lldp("Ethernet9/1"))}


def test_parse_name():
    assert si.parse_name("c2g-ou22l-compute") == ("L22", "compute")
    assert si.parse_name("c2g-ou37c-ingress") == ("C37", "ingress")
    assert si.parse_name("c2g-ou01l-iom") == ("BC01A", "iom")
    assert si.parse_name("c2g-ou01r-iom") == ("BC01B", "iom")
    assert si.parse_name("c2g-iom-05r") is None and si.parse_name("rack_summary.md") is None


def test_parse_lldp():
    assert si.parse_lldp(LLDP) == ("rabbit-c2g", 11, 1)
    assert si.parse_lldp(_lldp("Ethernet7")) == ("rabbit-c2g", 7, None)
    assert si.parse_lldp("") is None


def test_parse_macinv_tp():
    m = si.parse_macinv(MACINV["98039b7ecaf8"])
    assert m["serial"] == "WTH490625AM1A" and m["product"] == "Tioga Pass Single Side"
    assert m["family"] == "tiogapass" and m["bmc_mac"] == "98039b7ecafa"
    assert m["collected_at"] == "2025-08-13T18:47:22+00:00"


def test_parse_macinv_monolake():
    m = si.parse_macinv(MACINV["98039bba5e8e"])
    assert m["serial"] == "1PL91402435" and m["product"] == "Mono Lake-M.2 SATA"
    assert m["family"] == "monolake" and m["bmc_mac"] is None
    assert m["collected_at"] == "2025-07-25T01:07:54+00:00"


def test_summary_macs():
    s = si.summary_macs(SUMMARY)
    assert s["c2g-ou14r-bc"] == "98039b752b08" and s["c2g-ou01l-iom-bmc"] == "98039bba5e90"


def test_seed_places_and_imports(rack):
    d, g, db = rack
    plan = si.plan_seed(g, _tree(d, BASE), _fake_macinv)
    assert plan.skips == []
    out = si.apply_seed(db, d, plan)
    assert sorted(out["placed"]) == ["BC01A", "L22", "R14"]
    p = db.placements()
    assert p["L22"]["serial"] == "WTH490625AM1A" and p["L22"]["switch"] == "C"
    assert (p["L22"]["port"], p["L22"]["lane"]) == (11, 1) and p["R14"]["port"] == 28
    assert p["L22"]["host_mac"] == "98039b7ecaf8" and p["L22"]["bmc_mac"] == "98039b7ecafa"
    assert p["L22"]["who"] == "inventory-2025-08" and p["BC01A"]["who"] == "inventory-2025-07"
    assert p["BC01A"]["family"] == "monolake" and p["BC01A"]["bmc_mac"] == "98039bba5e90"
    imp = db.imported_runs("inventory")
    assert imp["L22"]["started_at"] == "2025-08-13T18:47:22+00:00"
    assert (d / imp["L22"]["artifacts"]["macinv-v"]).read_text() == MACINV["98039b7ecaf8"]
    assert out["deviations"] == {}


def test_tp_in_a_monolake_slot_is_a_deviation(rack):
    d, g, db = rack
    nodes = {"c2g-ou01r-iom": ("98039b7ecaf8", _lldp("Ethernet9/2"))}   # a TP where a sled goes
    out = si.apply_seed(db, d, si.plan_seed(g, _tree(d, nodes, summary=""), _fake_macinv))
    assert out["placed"] == ["BC01B"]
    assert out["deviations"] == {"BC01B": "kind: tiogapass in a bc-monolake slot"}


def test_shared_dir_resolved_by_summary(rack):
    d, g, db = rack
    nodes = dict(BASE, **{"c2g-ou14c-light": ("98039b752b08", None)})   # same dir as R14
    plan = si.plan_seed(g, _tree(d, nodes), _fake_macinv)
    assert [p["pos"] for p in plan.places if p["pos"] in ("R14", "C14")] == ["R14"]
    assert ("c2g-ou14c-light", "inventory link collides with R14") in plan.skips


def test_shared_dir_unresolved_skips_both(rack):
    d, g, db = rack
    nodes = {"c2g-ou14c-light": ("98039b752b08", _lldp("Ethernet28/2")),
             "c2g-ou14r-bc": ("98039b752b08", None)}
    plan = si.plan_seed(g, _tree(d, nodes, summary=""), _fake_macinv)
    assert plan.places == []
    assert {n for n, _ in plan.skips} == {"c2g-ou14c-light", "c2g-ou14r-bc"}


def test_seed_skips_with_reasons(rack):
    d, g, db = rack
    nodes = {"c2g-ou22l-compute": ("98039b7ecaf8", None),                          # no lldp
             "c2g-ou14r-bc": ("98039b752b08", _lldp("Et28/2", "rabbit-howlin")),    # wrong switch
             "c2g-ou40c-compute": ("98039bba5e8e", _lldp("Ethernet9/1"))}           # no such slot
    plan = si.plan_seed(g, _tree(d, nodes), _fake_macinv)
    why = dict(plan.skips)
    assert why["c2g-ou22l-compute"] == "no lldp"
    assert why["c2g-ou14r-bc"] == "neighbour rabbit-howlin, not rabbit-c2g"
    assert why["c2g-ou40c-compute"] == "not a slot of this rack: C40"
    assert plan.places == []


def test_duplicate_serial_skipped(rack):
    d, g, db = rack
    nodes = {"c2g-ou22l-compute": ("98039b7ecaf8", _lldp("Ethernet11/1"))}
    si.apply_seed(db, d, si.plan_seed(g, _tree(d, nodes), _fake_macinv))
    other = d / "o2"; other.mkdir()
    again = {"c2g-ou24l-compute": ("98039b7ecaf8", _lldp("Ethernet11/2"))}      # same serial, new slot
    plan = si.plan_seed(g, _tree(other, again), _fake_macinv, db=db)
    assert ("c2g-ou24l-compute", "serial WTH490625AM1A already placed at L22") in plan.skips


def test_seed_is_idempotent(rack):
    d, g, db = rack
    inv = _tree(d, BASE)
    si.apply_seed(db, d, si.plan_seed(g, inv, _fake_macinv, db=db))
    runs, events = len(db.imported_runs("inventory")), len(db.events_all())
    plan = si.plan_seed(g, inv, _fake_macinv, db=db)
    out = si.apply_seed(db, d, plan)
    assert out["placed"] == [] and {n for n, w in plan.skips if w == "already placed"} == set(BASE)
    assert len(db.imported_runs("inventory")) == runs and len(db.events_all()) == events


def test_cli_dry_run_writes_nothing(tmp_path):
    order = tmp_path / "c2g"; order.mkdir()
    (order / "geometry.json").write_text(json.dumps(_c2g()[0]))
    inv = _tree(order, BASE)
    fake = tmp_path / "macinv"
    fake.write_text("#!/bin/sh\necho 'latest inventory in x is from 2025-08-13T18:47:22Z (1 days ago)'\n"
                    "echo 'Board Mfg: Wistron, Product: Tioga Pass Single Side, Serial: S1, Product Serial: S1'\n")
    fake.chmod(0o755)
    r = subprocess.run([sys.executable, "-m", "flax_rack", "seed-inventory", "--dry-run",
                        "--inventory", str(inv), "--macinv", str(fake)],
                       cwd=order, capture_output=True, text=True,
                       env={"PYTHONPATH": str(pathlib.Path(__file__).parents[1]), "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr
    assert "placed" in r.stdout and "dry run" in r.stdout
    assert not (order / "order.db").exists() and not (order / "artifacts").exists()


# ---- rack state: unpowered tiles, imported inventory, BOM roles ----
def test_lab_state_unpowered_and_imported(tmp_path):
    from flax_rack.server import Rack, rack_state
    order = tmp_path / "c2g"; order.mkdir()
    (order / "geometry.json").write_text(json.dumps(_c2g()[0]))
    from flax_rack.geometry import load_geometry
    r = Rack(order, load_geometry(order / "geometry.json"), pxe_dir=str(tmp_path / "pxe"))
    si.apply_seed(r.db, order, si.plan_seed(r.g, _tree(order, BASE), _fake_macinv, db=r.db))
    st = rack_state(r)
    dv = {x["pos"]: x for x in st["devices"]}
    d = dv["L22"]
    assert d["unpowered"] is True and d["absent"] is False and d["role"] == "compute"
    assert d["imported_inventory"]["at"] == "2025-08-13T18:47:22+00:00"
    assert d["imported_inventory"]["artifacts"]["macinv-v"].startswith("artifacts/L22/")
    from flax_rack.server import App                    # the drawer's INV must actually load
    served = App.artifact_file(None, r, d["imported_inventory"]["artifacts"]["macinv-v"])
    assert served is not None and "HMA84GR7CJR4N-VK" in served.read_text()
    assert "inventory" not in (d.get("runs") or {})
    # a dark tile still names its hardware: serial + MACs from the placement
    assert d["serial"] == "WTH490625AM1A"
    assert d["host_mac"].replace(":", "").replace(".", "").lower() == "98039b7ecaf8"
    assert d["bmc_mac"].replace(":", "").replace(".", "").lower() == "98039b7ecafa"
    other = dv["C22"]                                   # a BOM slot nothing was placed in
    assert other["absent"] is True and other["unpowered"] is False
    assert other["imported_inventory"] is None and other["role"] == "compute"
    r.db.set_bmc_live("L22", True, "on", "2026-12-19T00:00:00+00:00")   # powered up later
    assert {x["pos"]: x for x in rack_state(r)["devices"]}["L22"]["unpowered"] is False


def test_blank_serial_or_failed_macinv_is_skipped(rack):
    d, g, db = rack
    MACINV["0c42a1000001"] = "latest inventory in x is from 2025-08-13T18:47:22Z (1 days ago)\n"
    nodes = {"c2g-ou24l-compute": ("0c42a1000001", _lldp("Ethernet11/2"))}
    plan = si.plan_seed(g, _tree(d, nodes, summary=""), _fake_macinv)
    assert plan.places == [] and plan.skips == [("c2g-ou24l-compute", "no serial in macinv")]


def test_run_macinv_failure_is_an_error(tmp_path):
    bad = tmp_path / "macinv"; bad.write_text("#!/bin/sh\necho 'no inventory in x' >&2\nexit 1\n")
    bad.chmod(0o755)
    with pytest.raises(RuntimeError, match="no inventory"):
        si.run_macinv(str(bad))(tmp_path)


def test_hand_placed_slot_is_not_unpowered(tmp_path):
    from flax_rack.server import Rack, rack_state
    from flax_rack.geometry import load_geometry
    order = tmp_path / "c2g"; order.mkdir()
    (order / "geometry.json").write_text(json.dumps(_c2g()[0]))
    r = Rack(order, load_geometry(order / "geometry.json"), pxe_dir=str(tmp_path / "pxe"))
    r.db.place("L22", serial="S1", product="Tioga Pass Single Side", family="tiogapass",
               switch="C", port=11, lane=1, host_mac="98039b7ecaf8", bmc_mac=None, who="ops")
    d = {x["pos"]: x for x in rack_state(r)["devices"]}["L22"]
    assert d["unpowered"] is False and d["serial"] == "S1"
