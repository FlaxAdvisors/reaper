"""A rack switch that is a shared SITE switch (geometry switch "ports": [...]): rackpost
looks only at the listed front-panel ports. RRORD-1041 (2026-12-15) uses turtle-gouda
(ios) as its mgmt switch and rabbit-edam (eos) as its ToR, both carrying the whole lab."""
import pytest
pytest.importorskip("flax_rack")
from flax_rack import devview
from flax_rack.discover import match
from flax_rack.geometry import GeometryError, parse_geometry
from flax_rack.switches import FdbEntry, scope_fdb
from flax_rungs.result import RungResult


def geo(mgmt_ports=[14, 15], tor_ports=[14, 15, 16, 17], **kw):
    d = {"order": "RRORD-1041", "sales": "S-ORD101041", "customer": "F4", "site": "eindhoven",
         "integration_tests": False,
         "network": {"vid": 32, "cidr": "172.32.0.0/16", "prefix": "rr1041-"},
         "switches": [
             {"id": "T", "role": "mgmt", "ou": 42, "model": "cisco", "nos": "ios",
              "mgmt_ip": "192.168.88.33", "ports": mgmt_ports},
             {"id": "E", "role": "tor", "ou": 41, "model": "arista", "nos": "eos",
              "mgmt_ip": "192.168.88.32", "ports": tor_ports}],
         "devices": [
             {"pos": "L12", "ou": 12, "h": 2, "col": "L", "kind": "lightning-head", "part": "",
              "links": {"mezz0": "T:14", "pcie0": "E:14/1", "pcie1": "E:16/1"}, "drives": "J07"},
             {"pos": "R12", "ou": 12, "h": 2, "col": "R", "kind": "lightning-head", "part": "",
              "links": {"mezz0": "T:15", "pcie0": "E:15/1", "pcie1": "E:17/1"}, "drives": "J07"},
             {"pos": "J07", "ou": 7, "h": 2, "col": None, "kind": "lightning", "part": ""}]}
    d.update(kw)
    if mgmt_ports is None:
        del d["switches"][0]["ports"]
    return parse_geometry(d)


# the turtle's table: our two nodes plus the rest of the lab on the same switch
FDB = [FdbEntry(32, "98039b74e628", "Gi1/0/14"), FdbEntry(32, "98039b74e62a", "Gi1/0/14"),
       FdbEntry(32, "98039b74f930", "Gi1/0/15"), FdbEntry(32, "98039b74f932", "Gi1/0/15"),
       FdbEntry(4, "aabbccddee01", "Gi1/0/6"), FdbEntry(2, "aabbccddee02", "Gi1/0/45"),
       FdbEntry(4, "aabbccddee03", "Te1/1/1")]


def test_ports_parse_and_default():
    g = geo()
    assert g.switches[0].ports == (14, 15) and g.switches[1].ports == (14, 15, 16, 17)
    assert geo(mgmt_ports=None).switches[0].ports == ()


def test_link_outside_the_watched_ports_is_refused():
    with pytest.raises(GeometryError, match="T:14.*not in switch T ports"):
        geo(mgmt_ports=[15])


@pytest.mark.parametrize("bad", ["14", [14, "x"], [0], [True]])
def test_bad_ports_refused(bad):
    with pytest.raises(GeometryError, match="ports"):
        geo(mgmt_ports=bad)


def test_shared_mgmt_switch_matches_only_its_ports():
    m = match(geo(), FDB, "T")
    assert m.devices["L12"].status == "found" and m.devices["L12"].bmc_mac == "98039b74e62a"
    assert m.devices["R12"].host_mac == "98039b74f930"
    assert m.unexpected == []


def test_without_ports_the_rest_of_the_switch_is_unexpected():
    # presence proof for the test above: the same table, no scope, flags the lab's MACs
    m = match(geo(mgmt_ports=None), FDB, "T")
    assert {p for p, _ in m.unexpected} == {6, 45}


def test_scope_fdb_keeps_only_watched_ports():
    sw = geo().switches[0]
    r = RungResult("pass", {"fdb": [e.__dict__ for e in FDB], "count": len(FDB)})
    s = scope_fdb(sw, r)
    assert {e["iface"] for e in s.detail["fdb"]} == {"Gi1/0/14", "Gi1/0/15"}
    assert s.detail["count"] == 4 and s.detail["switch_count"] == 7
    assert "ports 14, 15" in s.detail["headline"]
    unscoped = geo(mgmt_ports=None).switches[0]
    assert scope_fdb(unscoped, r) is r
    fail = RungResult("fail", {"error": "x"})
    assert scope_fdb(sw, fail) is fail


def test_tor_view_drops_neighbours_on_other_ports():
    g = geo()
    tor = g.switches[1]
    lldp = [{"local_iface": "Ethernet14/1", "remote_device": "rr1041-l12", "remote_port": "x"},
            {"local_iface": "Ethernet6/1", "remote_device": "other-node", "remote_port": "y"},
            {"local_iface": "Ethernet1/1", "remote_device": "rabbit-gouda", "remote_port": "z"}]
    raw = {("_rack", "lldp-E"): {"detail": {"lldp": lldp}}}
    rows = devview.tor_ports(g, tor, raw)
    seen = [r["iface"] for r in rows if r["seen"]]
    assert seen == ["Ethernet14/1"]


def test_four_digit_order_prefix_is_served():
    from flax_rack.server import prefix_ok
    assert prefix_ok("rr1041", lab=False) and prefix_ok("rr101", lab=False)
    assert not prefix_ok("rr10411", lab=False) and not prefix_ok("rr10", lab=False)
