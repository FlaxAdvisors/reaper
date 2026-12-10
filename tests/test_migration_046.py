"""Migration 046: rackpost.order_component.mac (a NIC port's MAC; same single writer)."""
import importlib.util
import pathlib

import flax_post

ROOT = pathlib.Path(flax_post.__file__).resolve().parent.parent


def _load():
    p = ROOT / "schema" / "versions" / "046_rackpost_component_mac.py"
    spec = importlib.util.spec_from_file_location("m046", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _sql(m, monkeypatch, fn="upgrade"):
    seen = []
    monkeypatch.setattr(m.op, "execute", lambda sql: seen.append(sql))
    getattr(m, fn)()
    return " ".join(" ".join(seen).lower().split())


def test_046_static(monkeypatch):
    m = _load()
    assert (m.revision, m.down_revision) == ("046000000001", "045000000001")
    assert m.__doc__.startswith("rackpost:")
    up = _sql(m, monkeypatch)
    assert "alter table rackpost.order_component add column mac macaddr" in up
    assert "create index order_component_mac on rackpost.order_component (mac)" in up
    assert " to flax_" not in up
    down = _sql(m, monkeypatch, "downgrade")
    assert "drop column mac" in down
