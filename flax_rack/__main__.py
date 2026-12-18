"""python -m flax_rack: rack-order CLI (import-bom, enable/disable, serve, discover, firmware,
qualify, deploy, done, run, fresh, process-report, close).

Order-dir commands act on the current directory (one dir per rack).
"""
import argparse
import json
import os
import sys
from pathlib import Path

from .geometry import load_geometry
from .orderdb import OrderDB


def _import_bom(a) -> int:
    from .bom_import import import_bom
    out = Path.cwd() / "geometry.json"
    if out.exists() and not a.force:
        print(f"{out} exists; pass --force to overwrite", file=sys.stderr)
        return 2
    geo, contradictions = import_bom(a.xlsx, order=a.order, customer=a.customer,
                                     site=a.site, vid=a.vid, prefix=a.prefix)
    out.write_text(json.dumps(geo, indent=2) + "\n")
    print(f"wrote {out}: {len(geo['devices'])} devices, {len(geo['switches'])} switches")
    for c in contradictions:
        print(f"contradiction: {c}")
    print("seed only: set rack tag, mgmt_ip, uplink_ports, iperf_server and any replaced"
          " switch model (the BOM names the original) by hand")
    return 0


def _seed_inventory(a) -> int:
    from . import seed_inventory as si
    from .geometry import load_geometry
    from .orderdb import OrderDB
    here = Path.cwd()
    if not (here / "geometry.json").is_file():
        print("no geometry.json here (run import-bom first)", file=sys.stderr)
        return 2
    g = load_geometry(here / "geometry.json")
    db = None
    if not a.dry_run or (here / "order.db").exists():
        db = OrderDB(here / "order.db")
        if not a.dry_run:
            db.init(g)
    plan = si.plan_seed(g, Path(a.inventory or here), si.run_macinv(a.macinv), db=db)
    if a.dry_run:
        out = {"placed": [p["pos"] for p in plan.places], "skipped": plan.skips,
               "deviations": {p["pos"]: p["deviation"] for p in plan.places if p["deviation"]}}
    else:
        out = si.apply_seed(db, here, plan)
    tag = " (dry run: nothing written)" if a.dry_run else ""
    print(f"placed {len(out['placed'])}{tag}: {' '.join(out['placed'])}")
    for name, why in out["skipped"]:
        print(f"skipped {name}: {why}")
    for pos, dv in out["deviations"].items():
        print(f"deviation {pos}: {dv}")
    return 0


def _enable(a) -> int:
    p = Path.cwd() / ".rackpost"
    if a.cmd == "enable":
        if not (Path.cwd() / "geometry.json").is_file():
            print("no geometry.json here", file=sys.stderr)
            return 2
        p.touch()
    else:
        p.unlink(missing_ok=True)
    print(f"{a.cmd}d {Path.cwd()}")
    return 0


def _serve(a) -> int:
    from .server import make_server
    if os.environ.get("RACKPOST_FAKE") == "1":
        from .fakes import fake_context_factory as factory
        print("RACKPOST_FAKE=1: fake switch/Kea/BMC (UI check only)")
    else:
        from .server import default_context_factory as factory
    srv = make_server(Path(a.root), port=a.port, bind=a.bind, context_factory=factory)
    if a.link_interval:
        srv.app.link_interval_s = a.link_interval
    srv.app.start_pollers()
    print(f"flax-rackpost: serving {a.root} on {a.bind}:{a.port}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.app.stop_pollers()
        srv.server_close()
    return 0


def _order_ctx(confirm=None):
    """(context, held stage lock) for the order dir in cwd; exits on a refusal.
    Creds are not read here (they load on Discover's first switch/BMC rung), so
    Close works with Kea alone."""
    from .server import RackLock, default_context_factory
    d = Path.cwd()
    g = load_geometry(d / "geometry.json")
    if confirm is not None and confirm != g.order:
        sys.exit(f"--confirm must be the order id {g.order}")
    db = OrderDB(d / "order.db")
    db.init(g)
    lock = RackLock(d)
    if not lock.acquire():
        sys.exit("a stage is already running for this rack")
    try:
        return default_context_factory(d, g, db), lock
    except BaseException:
        lock.release()
        raise


def _discover(a) -> int:
    from .creds import CredsError
    from .stages import run_discover
    if not a.pos and a.confirm is None:
        sys.exit("a rack-wide discover may power-cycle nodes: --confirm <order id> "
                 "(or --pos for some positions)")
    ctx, lock = _order_ctx(None if a.pos else a.confirm)
    try:
        run_discover(ctx, positions=a.pos or None)
    except (CredsError, ValueError) as e:
        sys.exit(str(e))
    finally:
        lock.release()
    for (pos, rung), r in sorted(ctx.db.latest_runs().items()):
        print(f"{pos:8s} {rung:12s} {r['verdict'] or r['status']}")
    return 0


def _firmware(a) -> int:
    from .creds import CredsError
    from .firmware import FIRMWARE_RUNGS, run_firmware
    ctx, lock = _order_ctx()
    try:
        run_firmware(ctx, positions=a.pos or None)
    except (CredsError, ValueError) as e:
        sys.exit(str(e))
    finally:
        lock.release()
    lr = ctx.db.latest_runs()
    keys = sorted({k for k, rung in lr if rung in FIRMWARE_RUNGS})
    for key in keys:
        for rung in FIRMWARE_RUNGS:
            r = lr.get((key, rung))
            if r:
                det = r["detail"] or {}
                print(f"{key:12s} {rung:18s} {r['verdict'] or r['status']:5s} "
                      f"{det.get('state') or '':8s} {det.get('headline') or ''}")
    return 0


def _qualify(a) -> int:
    from .creds import CredsError
    from .qualify import device_rungs, qualify_passed, qualify_why, run_qualify
    if not a.pos and a.confirm is None:
        sys.exit("a rack-wide qualify power-cycles every host: --confirm <order id> "
                 "(or --pos for some positions)")
    ctx, lock = _order_ctx(None if a.pos else a.confirm)
    try:
        run_qualify(ctx, positions=a.pos or None)
    except (CredsError, ValueError) as e:
        sys.exit(str(e))
    finally:
        lock.release()
    lr = ctx.db.latest_runs()
    for d in ctx.g.devices:
        if a.pos and d.pos not in a.pos:
            continue
        for rung in device_rungs(d):
            r = lr.get((d.pos, rung))
            if r:
                det = r["detail"] or {}
                why = det.get("error") or det.get("reason") or ""
                print(f"{d.pos:8s} {rung:14s} {r['verdict'] or r['status']}"
                      + (f"  {why}" if why else ""))
    ok, bad = qualify_passed(ctx.db, ctx.g)
    why = qualify_why(lr, ctx.g)
    print("qualify: rack passed" if ok else "qualify: not passed: "
          + ", ".join(f"{p} ({why[p]})" if p in why else p for p in bad))
    return 0 if ok else 1


def _waive_arg(items, reason) -> dict | None:
    """--waive POS:RUNG[,RUNG] (repeatable) + one --reason -> run_deploy's waive dict."""
    if not items:
        if reason:
            sys.exit("--reason goes with --waive POS:RUNG")
        return None
    if not reason or not reason.strip():
        sys.exit("a waiver needs --reason \"...\" (it is recorded in order.db)")
    out: dict[str, dict] = {}
    for it in items:
        pos, sep, rungs = it.partition(":")
        names = [r for r in rungs.split(",") if r]
        if not sep or not pos or not names:
            sys.exit(f"--waive {it!r}: want POS:RUNG[,RUNG]")
        w = out.setdefault(pos, {"rungs": [], "reason": reason})
        w["rungs"] += [r for r in names if r not in w["rungs"]]
    return out


def _who(by) -> str:
    if by:
        return by
    import getpass
    try:
        return "cli " + (os.environ.get("SUDO_USER") or getpass.getuser())
    except Exception:                       # noqa: BLE001 -- a label only
        return "cli"


def _deploy(a) -> int:
    from .creds import CredsError
    from .deploy import GateError, deploy_passed, deploy_rungs, deploy_why, run_deploy
    if not a.pos and a.confirm is None:
        sys.exit("a rack-wide deploy reinstalls every host: --confirm <order id> "
                 "(or --pos for some positions)")
    waive = _waive_arg(a.waive, a.reason)
    ctx, lock = _order_ctx(None if a.pos else a.confirm)
    try:
        run_deploy(ctx, positions=a.pos or None, from_phase=a.from_phase,
                   reinstall=a.reinstall, waive=waive, who=_who(a.by))
    except (CredsError, GateError) as e:
        sys.exit(str(e))
    finally:
        lock.release()
    lr = ctx.db.latest_runs()
    for d in ctx.g.devices:
        if a.pos and d.pos not in a.pos:
            continue
        for rung in deploy_rungs(d):
            r = lr.get((d.pos, rung))
            if r:
                det = r["detail"] or {}
                why = det.get("error") or det.get("reason") or det.get("headline") or ""
                print(f"{d.pos:8s} {rung:16s} {r['verdict'] or r['status']}"
                      + (f"  {why}" if why else ""))
    ha = ctx.db.ha_mode()
    if ha:
        print(f"HA mode delivered: {ha['mode']} on {', '.join(ha['devices'])}"
              + (f" (missing: {', '.join(ha['missing'])})" if ha["missing"] else ""))
    ok, bad = deploy_passed(ctx.db, ctx.g)
    why = deploy_why(lr, ctx.g)
    mine = [p for p in bad if not a.pos or p in a.pos]
    print("deploy: deployed" if not mine else "deploy: not deployed: "
          + ", ".join(f"{p} ({why[p]})" for p in mine))
    return 0 if not mine else 1


def _done(a) -> int:
    from .creds import CredsError
    from .done import DONE_RUNGS, run
    if not a.pos and a.confirm is None:
        sys.exit("a rack-wide done clears every node's boot override and rewrites the "
                 "customer CSVs: --confirm <order id> (or --pos for some positions)")
    ctx, lock = _order_ctx(None if a.pos else a.confirm)
    try:
        out = run(ctx, positions=a.pos or None)
    except (CredsError, ValueError, RuntimeError) as e:
        sys.exit(str(e))
    finally:
        lock.release()
    lr = ctx.db.latest_runs()
    for pos in out["devices"]:
        for rung in DONE_RUNGS:
            r = lr.get((pos, rung))
            if r:
                det = r["detail"] or {}
                why = det.get("headline") or det.get("error") or det.get("reason") or ""
                print(f"{pos:8s} {rung:12s} {r['verdict'] or r['status']}"
                      + (f"  {why}" if why else ""))
    if out["csv"] is None:
        print("done: cancelled, csv not written")
        return 1
    for p in out["csv"].values():
        print(f"wrote {p}")
    bad = [p for p, vs in out["devices"].items()
           if any(v in ("fail", "unmeasured") for v in vs.values())]
    print("done: clean" if not bad else f"done: not clean: {', '.join(bad)}")
    return 0 if not bad else 1


def _run(a) -> int:
    """A whole Run in the foreground (holds the stage lock throughout), or --continue a
    held / interrupted one."""
    from .creds import CredsError
    from .deploy import GateError
    from .server import DRAIN_FILE, DRAINING
    from . import run as runmod
    if a.cont == (a.confirm is not None):
        sys.exit("run --confirm <order id> [--reinstall <order id>], or run --continue")
    if a.cont and a.reinstall is not None:
        sys.exit("--reinstall is chosen when the Run starts, not at --continue")
    if a.reinstall is not None and a.reinstall != a.confirm:
        sys.exit("--reinstall wipes installed disks: type the order id again "
                 "(--reinstall <order id>)")
    if DRAIN_FILE.exists():
        sys.exit(DRAINING)
    waive = _waive_arg(a.waive, a.reason)
    ctx, lock = _order_ctx(None if a.cont else a.confirm)
    try:
        if a.cont:
            rp = ctx.db.run_plan()
            if rp and rp["state"] == "running":         # we hold the lock: its process died
                rp = ctx.db.interrupt_run_plan()
            if not rp or rp["state"] not in runmod.CONTINUABLE:
                sys.exit("no held or interrupted Run to continue")
            runmod.cont(ctx, rp["id"], waive=waive, who=_who(a.by))
            rid = rp["id"]
        else:
            if waive:
                sys.exit("--waive goes with --continue (the gate is read at the hold)")
            rid = runmod.run(ctx, who=_who(a.by), reinstall=a.reinstall == ctx.g.order)
    except (CredsError, GateError, RuntimeError) as e:
        sys.exit(str(e))
    finally:
        lock.release()
    rp = ctx.db.run_plan(rid)
    print(f"run {rid}: {rp['state']} (stage {rp['stage']})")
    for k, bs in (rp["held"] or {}).items():
        print(f"  held {k:10s} {'; '.join(bs)}")
    for k, why in (rp["out"] or {}).items():
        print(f"  out  {k:10s} {why}")
    if rp["state"] == "held":
        print("continue to Deploy with: python -m flax_rack run --continue "
              "[--waive POS:RUNG --reason \"...\"]")
    return 0 if rp["state"] == "done" else 1


def _fresh(a) -> int:
    from .deploy import clean_who
    from .server import DRAIN_FILE, DRAINING
    from .stages import start_fresh
    if not (a.reason or "").strip():
        sys.exit("--reason is required: why this order starts over")
    if DRAIN_FILE.exists():
        sys.exit(DRAINING)
    ctx, lock = _order_ctx(a.confirm)
    try:
        if ctx.db.closed_at():
            sys.exit("order is closed")
        out = start_fresh(ctx.dir, ctx.db, clean_who(_who(a.by)), a.reason.strip())
    finally:
        lock.release()
    print(f"pass {out['pass']['id']} started; earlier runs and waivers are history"
          + (f"; kept {', '.join(out['renamed'])}" if out["renamed"] else ""))
    return 0


def _process_report(a) -> int:
    from . import process_report
    d = Path.cwd()
    g = load_geometry(d / "geometry.json")
    db = OrderDB(d / "order.db")
    db.init(g)
    print(f"wrote {process_report.write(d, g, db)}")
    return 0


def _snapshot(a) -> int:
    from .kea_client import KeaError
    from .stages import snapshot
    ctx, lock = _order_ctx(a.confirm)
    try:
        if not ctx.g.lab:
            print("snapshot is for lab racks (an order is closed with `close`)", file=sys.stderr)
            return 2
        out = snapshot(ctx)
    except KeaError as e:
        print(f"snapshot failed: {e}", file=sys.stderr)
        return 1
    finally:
        lock.release()
    print(f"snapshot of pass {out['pass']}: {len(out['files'])} file(s) in {out['dir']}; "
          f"archived {out['archived'].get('devices', 0)} device(s); the rack stays open")
    return 0


def _close(a) -> int:
    from .kea_client import KeaError
    from .stages import close_order
    ctx, lock = _order_ctx(a.confirm)
    try:
        out = close_order(ctx)
    except KeaError as e:
        print(f"close failed, order stays open: {e}", file=sys.stderr)
        return 1
    finally:
        lock.release()
    print(f"closed {ctx.g.order}; archived {out['archived'].get('devices', 0)} device(s); "
          f"{out['released']} reservation(s) released")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m flax_rack")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("import-bom", help="seed ./geometry.json from a BOM .xlsx")
    p.add_argument("xlsx")
    p.add_argument("--order", required=True)
    p.add_argument("--customer", required=True)
    p.add_argument("--site", required=True)
    p.add_argument("--vid", type=int, required=True)
    p.add_argument("--prefix", required=True, help="hostname prefix, e.g. rr101-")
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=_import_bom)
    p = sub.add_parser("seed-inventory", help="lab rack: place collected node folders "
                       "(c2g-ou<NN><l|c|r>-<role> -> post-<mac>/latest) + their offline macinv")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--inventory", default=None, help="dir holding the node folders (default: here)")
    p.add_argument("--macinv", default="/opt/flax/bin/macinv")
    p.set_defaults(fn=_seed_inventory)
    for name in ("enable", "disable"):
        sub.add_parser(name, help=f"{name} serving of this order dir").set_defaults(fn=_enable)
    p = sub.add_parser("serve", help="run the HTTP daemon")
    p.add_argument("--root", default="/export/nodes")
    p.add_argument("--port", type=int, default=8452)
    p.add_argument("--bind", default="127.0.0.1")
    p.add_argument("--link-interval", type=int, default=None, metavar="S",
                   help="switch link poll period (default 30 s; shorter for a fake-mode check)")
    p.set_defaults(fn=_serve)
    p = sub.add_parser("discover", help="run Discover for this order dir (powers on / cycles "
                                         "nodes not in the live image)")
    p.add_argument("--pos", action="extend", nargs="+", metavar="P",
                   help="only these positions / switch ids (--pos L37 A)")
    p.add_argument("--confirm", metavar="ORDER", help="the order id (required without --pos)")
    p.set_defaults(fn=_discover)
    p = sub.add_parser("firmware", help="read firmware versions (detect only; never flashes)")
    p.add_argument("--pos", action="extend", nargs="+", metavar="P",
                   help="only these positions / switch ids (--pos L37 A)")
    p.set_defaults(fn=_firmware)
    p = sub.add_parser("qualify", help="run Qualify for this order dir (or some positions)")
    p.add_argument("--pos", action="extend", nargs="+", metavar="P",
                   help="only these positions (--pos L37 C37 or repeated)")
    p.add_argument("--confirm", metavar="ORDER", help="the order id (required without --pos)")
    p.set_defaults(fn=_qualify)
    p = sub.add_parser("deploy", help="install Ubuntu 24.04, flax_user, HA bond + HA test "
                                      "on Qualify-passed nodes (wipes their disks)")
    p.add_argument("--pos", action="extend", nargs="+", metavar="P",
                   help="only these positions (--pos C37 R37 or repeated)")
    p.add_argument("--confirm", metavar="ORDER", help="the order id (required without --pos)")
    p.add_argument("--from", dest="from_phase", default="install", choices=("install", "firstboot", "checks", "iperf", "stress"),
                   help="firstboot: skip the install (boot the installed OS, then the rest); "
                        "iperf / stress: re-run just those phases on deployed nodes")
    p.add_argument("--reinstall", metavar="ORDER",
                   help="the order id: reinstall nodes whose install already passed")
    p.add_argument("--waive", action="append", metavar="POS:RUNG[,RUNG]",
                   help="let POS through the Qualify gate despite these failed rungs "
                        "(recorded with --reason)")
    p.add_argument("--reason", help="why the waived rungs may be accepted (recorded)")
    p.add_argument("--by", help="who waives (default: the login)")
    p.set_defaults(fn=_deploy)
    p = sub.add_parser("done", help="end summary (SDR/SEL + installed OS), clear the boot "
                                    "override + hostname iPXE file (no power action), "
                                    "write the customer CSVs")
    p.add_argument("--pos", action="extend", nargs="+", metavar="P",
                   help="only these positions (--pos C37 R37 or repeated)")
    p.add_argument("--confirm", metavar="ORDER", help="the order id (required without --pos)")
    p.set_defaults(fn=_done)
    p = sub.add_parser("run", help="Run: Discover -> Firmware -> Qualify -> Deploy -> Done; "
                                    "held before Deploy on any failure (then --continue)")
    p.add_argument("--confirm", metavar="ORDER", help="the order id (starts a Run)")
    p.add_argument("--reinstall", metavar="ORDER",
                   help="the order id again: reinstall nodes already installed (wipes their "
                        "disks); default: installed nodes deploy from firstboot")
    p.add_argument("--continue", dest="cont", action="store_true",
                   help="continue the held / interrupted Run to Deploy -> Done")
    p.add_argument("--waive", action="append", metavar="POS:RUNG[,RUNG]",
                   help="with --continue: let POS through the Deploy gate on these rungs")
    p.add_argument("--reason", help="why the waived rungs may be accepted (recorded)")
    p.add_argument("--by", help="who (default: the login)")
    p.set_defaults(fn=_run)
    p = sub.add_parser("fresh", help="start fresh: a new pass (earlier runs, waivers and CSVs "
                                     "leave the tiles, gates and reports; nothing is deleted)")
    p.add_argument("--confirm", required=True, metavar="ORDER")
    p.add_argument("--reason", required=True, help="why the order starts over (recorded)")
    p.add_argument("--by", help="who (default: the login)")
    p.set_defaults(fn=_fresh)
    sub.add_parser("process-report", help="write the internal process report (every attempt "
                                          "of every pass) into this order dir"
                   ).set_defaults(fn=_process_report)
    p = sub.add_parser("snapshot", help="lab rack: archive this pass (process report, CSVs) "
                                        "and keep the rack open")
    p.add_argument("--confirm", required=True, metavar="RACK")
    p.set_defaults(fn=_snapshot)
    p = sub.add_parser("close", help="release this rack's reservations and close it")
    p.add_argument("--confirm", required=True, metavar="ORDER")
    p.set_defaults(fn=_close)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
