"""Migration 045: rackpost.order_rack (rackpost lane; single writer flax_control)."""
import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load():
    p = ROOT / "schema" / "versions" / "045_rackpost_order_rack.py"
    spec = importlib.util.spec_from_file_location("m045", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _sql(m, monkeypatch, fn="upgrade"):
    seen = []
    monkeypatch.setattr(m.op, "execute", lambda sql: seen.append(sql))
    getattr(m, fn)()
    return " ".join(" ".join(seen).lower().split())


def test_045_static(monkeypatch):
    m = _load()
    assert (m.revision, m.down_revision) == ("045000000001", "044000000001")
    assert m.__doc__.startswith("rackpost:")
    up = _sql(m, monkeypatch)
    assert "create table rackpost.order_rack" in up
    assert "unique (order_id, sales, rack_index)" in up
    assert "grant select, insert, delete on rackpost.order_rack to flax_control" in up
    assert up.count(" to flax_") == 1
    assert "drop table rackpost.order_rack" in _sql(m, monkeypatch, "downgrade")
