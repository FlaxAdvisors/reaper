"""reaper rack-finish: per-tab preview/finish against fake HTTP."""
import json
from pathlib import Path

import pytest

pytest.importorskip("openpyxl")
from reapercli.__main__ import Context  # noqa: E402
from reapercli.lib.guards import Refused  # noqa: E402
from tests.test_reapercli_rack_sheet import make_book  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def tiles(done=45, empty=3, blocked=0):
    return ([{"pos": "37L", "status": "done"}] * done + [{"pos": "x", "status": "empty"}] * empty
            + [{"pos": "y", "status": "blocked"}] * blocked)


class Opener:
    def __init__(self, blocked_on=None):
        self.calls, self.blocked_on = [], blocked_on

    def open(self, req, timeout=None):
        body = json.loads(req.data) if req.data else None
        self.calls.append((req.get_method(), req.full_url, body))
        out = {"ok": True, "slots": tiles(), "blockers": [], "archived": {"devices": 48}}
        if req.full_url.endswith("rack-preview") and body["rack_sn"] == self.blocked_on:
            out = {"ok": True, "slots": tiles(44, 3, 1), "blockers": [{"pos": "r1c1", "serial": "SN-A1", "why": "unknown"}]}
        if req.get_method() == "DELETE":
            out = {"devices": 48}
        return self

    def read(self):
        return json.dumps(self._out()).encode()

    status = 200

    def _out(self):
        method, url, body = self.calls[-1]
        if method == "DELETE":
            return {"devices": 48}
        if url.endswith("rack-preview"):
            if body["rack_sn"] == self.blocked_on:
                return {"ok": True, "slots": tiles(44, 3, 1), "blockers": [{"pos": "r1c1", "serial": "SN-A1", "why": "unknown"}]}
            return {"ok": True, "slots": tiles(), "blockers": []}
        return {"ok": True, "archived": {"devices": 48}}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def ctx(tmp_path):
    (tmp_path / ".vault_pass_eindhoven").write_text("x\n")
    return Context(root=ROOT, home=tmp_path, hostname="orbit")


def go(tmp_path, args, opener, guard=lambda s, c: None):
    from reapercli.commands import rack_finish
    return rack_finish.run(["eindhoven", *args], ctx(tmp_path), opener=opener, guard=guard)


def book(tmp_path, n=3):
    f = tmp_path / "r.xlsx"
    make_book(f, sns=tuple(f"00000{i}" for i in range(1, n + 1)))
    return str(f)


def test_rack_index_numbering_from_first_index(tmp_path):
    o = Opener()
    assert go(tmp_path, [book(tmp_path), "--order", "RRORD-T", "--sales", "S-T1", "--tabs", "2-3"], o) == 0
    posts = [(u.rsplit("/", 1)[1], b["rack_index"], b["rack_sn"]) for m, u, b in o.calls]
    assert posts == [("rack-preview", 1, "000002"), ("finish-rack", 1, "000002"),
                     ("rack-preview", 2, "000003"), ("finish-rack", 2, "000003")]
    assert all(isinstance(b["rack_index"], int) and len(b["grid"]) == 16 for _, _, b in o.calls)
    assert o.calls[0][1].startswith("http://127.0.0.1:8446/")
    assert o.calls[0][2]["template"] == "ocp-48-3x16"


def test_stops_at_first_blocked_rack(tmp_path, capsys):
    o = Opener(blocked_on="000002")
    rc = go(tmp_path, [book(tmp_path), "--order", "RRORD-T", "--sales", "S-T1", "--tabs", "1-3"], o)
    assert rc == 1
    kinds = [u.rsplit("/", 1)[1] for _, u, _ in o.calls]
    assert kinds == ["rack-preview", "finish-rack", "rack-preview"]
    out = capsys.readouterr().out
    assert "rack 1  000001  45 done, 0 blocked, 3 empty" in out and "SN-A1" in out


def test_dry_run_never_finishes(tmp_path):
    o = Opener()
    assert go(tmp_path, [book(tmp_path), "--order", "RRORD-T", "--sales", "S-T1", "--tabs", "1-3",
                         "--dry-run"], o) == 0
    assert [u.rsplit("/", 1)[1] for _, u, _ in o.calls] == ["rack-preview"] * 3


def test_remove_needs_yes(tmp_path, capsys):
    o = Opener()
    assert go(tmp_path, ["--remove", "--order", "RRORD-T", "--rack-sn", "RACK-T1"], o) == 0
    assert o.calls == [] and "plan only" in capsys.readouterr().out
    assert go(tmp_path, ["--remove", "--order", "RRORD-T", "--rack-sn", "RACK-T1", "--yes"], o) == 0
    m, u, _ = o.calls[0]
    assert m == "DELETE" and "order=RRORD-T" in u and "rack=RACK-T1" in u


def test_refuses_off_the_vip_holder(tmp_path):
    def guard(s, c):
        raise Refused("not the VIP holder")
    o = Opener()
    with pytest.raises(Refused):
        go(tmp_path, [book(tmp_path), "--order", "O", "--sales", "S", "--tabs", "1"], o, guard)
    assert o.calls == []


def test_registered_in_main():
    from reapercli.__main__ import COMMANDS, USAGE
    assert COMMANDS["rack-finish"] == "reapercli.commands.rack_finish" and "rack-finish" in USAGE


def test_unreachable_flax_post_is_a_message_not_a_traceback(tmp_path, capsys):
    import urllib.error

    class Down:
        def open(self, req, timeout=None):
            raise urllib.error.URLError("connection refused")
    assert go(tmp_path, [book(tmp_path), "--order", "RRORD-T", "--sales", "S-T1", "--tabs", "1"],
              Down()) == 1
    out = capsys.readouterr().out
    assert "check the archive" in out and "refused" in out


def test_timeout_is_a_message_and_finish_gets_600s(tmp_path, capsys):
    seen = []

    class Slow(Opener):
        def open(self, req, timeout=None):
            seen.append((req.full_url.rsplit("/", 1)[1], timeout))
            if req.full_url.endswith("finish-rack"):
                raise TimeoutError("timed out")
            return super().open(req, timeout)
    assert go(tmp_path, [book(tmp_path), "--order", "RRORD-T", "--sales", "S-T1", "--tabs", "1"],
              Slow()) == 1
    assert "check the archive" in capsys.readouterr().out
    assert seen == [("rack-preview", 120), ("finish-rack", 600)]
