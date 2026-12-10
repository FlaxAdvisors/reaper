"""reaper rack-finish <site> <xlsx> --order O --sales S --tabs SPEC [--first-index 1]
[--template T] [--dry-run]; reaper rack-finish <site> --remove --order O --rack-sn R [--yes].

Runs on the site's VIP holder: flax_post (local web port) previews and finishes each
rack from the integrator workbook, flax_control deletes an archived rack again."""
import argparse
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from reapercli.lib import rack_sheet
from reapercli.lib.guards import Refused
from reapercli.lib.hapath import vip_holder
from reapercli.lib.inventory import _group_vars, site_hosts
from reapercli.lib.sites import ScopeError, resolve_scope

DEFAULT_POST_PORT = 8446


class CallFailed(Exception):
    """flax-post / flax-control did not answer; the server may still have finished."""


def _vip_guard(site, ctx):
    sh = site_hosts(site, ctx.root, ctx.hostname)
    holder = vip_holder(sh, ctx.runner)
    here = ctx.hostname.split(".")[0]
    if holder != here:
        raise Refused(f"{site.name}: rack-finish runs on the VIP holder "
                      f"({holder or 'no single holder'}), this host is {here}")


def _post_url(site) -> str:
    port = DEFAULT_POST_PORT
    for g in ("all", "jumphosts"):
        port = _group_vars(site, g).get("apply_flax_post_web_port", port)
    return f"http://127.0.0.1:{port}"


def _tally(slots) -> str:
    n = {"done": 0, "blocked": 0, "empty": 0}
    for t in slots if isinstance(slots, list) else []:
        st = t.get("status") if isinstance(t, dict) else None
        if st in n:
            n[st] += 1
    return f"{n['done']} done, {n['blocked']} blocked, {n['empty']} empty"


def _call(opener, method, url, body=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise CallFailed(f"{method} {url} failed: {getattr(e, 'reason', e)}; the server may "
                      "still have finished: check the archive, re-running replaces") from None


def _blockers(js) -> list:
    if js.get("blockers"):
        return [f"  {b.get('pos')}  {b.get('serial')}  {b.get('why')}" for b in js["blockers"]]
    return [f"  {js.get('reason') or js.get('error') or 'no reason given'}"]


def _remove(a, site, opener) -> int:
    if not a.order or not a.rack_sn:
        raise ScopeError("rack-finish --remove needs --order and --rack-sn")
    print(f"remove archived rack {a.rack_sn} of order {a.order} at {site.name}")
    if not a.yes:
        print("(plan only: add --yes to delete)")
        return 0
    base = os.environ.get("FLAX_CONTROL_URL", "http://127.0.0.1:8000")
    q = urllib.parse.urlencode({"order": a.order, "rack": a.rack_sn})
    code, js = _call(opener, "DELETE", f"{base}/api/v1/order-archive?{q}")
    if code == 200:
        print(f"removed: {js.get('devices')} devices")
        return 0
    print(f"FAIL {code}: {js.get('error') or js}")
    return 1


def run(argv: list, ctx, opener=None, guard=None) -> int:
    try:
        return _run(argv, ctx, opener, guard)
    except CallFailed as e:
        print(f"FAIL: {e}")
        return 1


def _run(argv: list, ctx, opener=None, guard=None) -> int:
    sites, rest = resolve_scope(argv, ctx.root, ctx.home)
    if len(sites) != 1:
        raise ScopeError("reaper rack-finish: name one site")
    site = sites[0]
    p = argparse.ArgumentParser(prog="reaper rack-finish")
    p.add_argument("xlsx", nargs="?")
    p.add_argument("--order")
    p.add_argument("--sales")
    p.add_argument("--tabs")
    p.add_argument("--first-index", type=int, default=1)
    p.add_argument("--template", default="ocp-48-3x16")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--remove", action="store_true")
    p.add_argument("--rack-sn")
    p.add_argument("--yes", action="store_true")
    a = p.parse_args(rest)
    opener = opener or urllib.request.build_opener()
    (guard or _vip_guard)(site, ctx)
    if a.remove:
        return _remove(a, site, opener)
    if not (a.xlsx and a.order and a.sales and a.tabs):
        raise ScopeError("rack-finish needs <xlsx> --order --sales --tabs")
    racks = rack_sheet.read_tabs(a.xlsx, rack_sheet.parse_tabs(a.tabs))
    base = _post_url(site)
    for i, rack in enumerate(racks):
        idx = a.first_index + i
        body = {"order": a.order, "sales": a.sales, "rack_index": idx, "rack_sn": rack["rack_sn"],
                "template": a.template, "grid": rack["grid"]}
        code, js = _call(opener, "POST", f"{base}/api/v1/orders/rack-preview", body)
        if code != 200 or not js.get("ok") or js.get("blockers"):
            print(f"rack {idx}  {rack['rack_sn']}  BLOCKED (tab {rack['tab']}):")
            print("\n".join(_blockers(js)))
            return 1
        print(f"rack {idx}  {rack['rack_sn']}  {_tally(js.get('slots'))}")
        if a.dry_run:
            continue
        code, js = _call(opener, "POST", f"{base}/api/v1/orders/finish-rack", body,
                         timeout=600)
        if code != 200 or not js.get("ok"):
            print(f"rack {idx}  {rack['rack_sn']}  FINISH FAILED ({code}):")
            print("\n".join(_blockers(js)))
            return 1
        arch = js.get("archived") or {}
        print(f"rack {idx}  {rack['rack_sn']}  archived " +
              ", ".join(f"{k}={v}" for k, v in arch.items()))
    return 0
