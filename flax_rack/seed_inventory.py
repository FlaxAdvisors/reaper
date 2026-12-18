"""Seed a lab rack's placements from collected node folders (c2g, 2025-08).

An order dir's inventory holds the old post layout: post-<hostmac>/latest/ (dmidecode,
lldpcli, FRU, ...) and one c2g-ou<NN><l|c|r>-<role> symlink per node naming its slot.
Each node becomes a placement (serial / product / MACs / the rabbit-c2g port its LLDP
saw) and an IMPORTED inventory run carrying its offline `macinv -v -d` text, so the UI
shows the parts while the rack is unpowered. Blank beats wrong: an ambiguous node is
skipped with a reason, never placed by guess; a placement is never overwritten.
"""
import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .geometry import Geometry, deviation
from .orderdb import norm_mac
from .report import INVENTORY_ART, INVENTORY_RUNG

RACK_SWITCH = "rabbit-c2g"      # the as-built Arista every c2g node's LLDP names
SWITCH_ID = "C"                 # its id in the c2g geometry (bom_import.C2G_SWITCH)

_NAME_RE = re.compile(r"^c2g-ou(\d\d)([lcr])-([a-z0-9]+)$")
_PORT_RE = re.compile(r"PortID:\s+ifname\s+\S*?(\d+)(?:/(\d+))?\s*$", re.M)
_SYS_RE = re.compile(r"SysName:\s+(\S+)")
_WHEN_RE = re.compile(r"latest inventory in \S+ is from (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)Z")
_SUMMARY_RE = re.compile(r"^\s*(c2g-\S+)\s+([0-9a-f]{2}(?::[0-9a-f]{2}){5})\s*$", re.M | re.I)
_FAMILIES = (("Tioga Pass", "tiogapass"), ("SV7220G3", "tiogapass"),
             ("Mono Lake", "monolake"), ("Leopard", "leopard"))


def parse_name(name: str) -> tuple[str, str] | None:
    """'c2g-ou22l-compute' -> ('L22', 'compute'); an -iom name is a Bryce Canyon sled:
    'c2g-ou01l-iom' -> ('BC01A', 'iom'), r -> side B. Anything else -> None."""
    m = _NAME_RE.match(name)
    if not m:
        return None
    ou, col, role = m.groups()
    if role == "iom":
        return f"BC{ou}{'A' if col == 'l' else 'B'}", role
    return f"{col.upper()}{ou}", role


def parse_lldp(text: str) -> tuple[str, int, int | None] | None:
    """(sysname, port, lane) of the first LLDP neighbour in lldpcli show neigh text."""
    sm, pm = _SYS_RE.search(text or ""), _PORT_RE.search(text or "")
    if not sm or not pm:
        return None
    return sm.group(1), int(pm.group(1)), int(pm.group(2)) if pm.group(2) else None


def _field(line: str, key: str) -> str | None:
    m = re.search(rf"(?:^|, ){re.escape(key)}:\s*([^,]*)", line)
    return m.group(1).strip() or None if m else None


def parse_macinv(text: str) -> dict:
    """{serial, product, family, bmc_mac, collected_at} from `macinv -v -d` text."""
    lines = (text or "").splitlines()
    board = next((ln for ln in lines if ln.startswith("Board Mfg:")), "")
    base = next((ln for ln in lines if ln.startswith("Base Board Serial:")), "")
    product = _field(board, "Product")
    serial = _field(board, "Product Serial") or _field(base, "Base Board Serial") \
        or _field(board, "Serial")
    bmc = None
    for key in ("BMC MAC8", "BMC MAC1"):
        v = next((ln.split(":", 1)[1].strip() for ln in lines if ln.startswith(key + ":")), "")
        if v and norm_mac(v) != "000000000000":
            bmc = norm_mac(v)
            break
    system = next((ln for ln in lines if ln.startswith("System Mfg:")), "")
    ident = f"{product or ''} {_field(system, 'Product Name') or ''}"
    fam = next((f for k, f in _FAMILIES if k in ident), None)
    when = _WHEN_RE.search(text or "")
    return {"serial": serial, "product": product, "family": fam, "bmc_mac": bmc,
            "collected_at": f"{when.group(1)}+00:00" if when else None}


def summary_macs(text: str) -> dict[str, str]:
    """rack_summary.md's MAC/BMC lines -> {name: mac12} (host names and <name>-bmc)."""
    return {n: norm_mac(m) for n, m in _SUMMARY_RE.findall(text or "")}


@dataclass
class SeedPlan:
    places: list[dict] = field(default_factory=list)
    skips: list[tuple[str, str]] = field(default_factory=list)


def plan_seed(g: Geometry, inv_dir: Path, run_macinv, db=None) -> SeedPlan:
    """What seeding would place / skip (writes nothing). `db` (the order's OrderDB, when
    there is one) turns already-placed slots and serials into skips."""
    inv_dir = Path(inv_dir)
    slots = {d.pos for d in g.devices}
    placed = db.placements() if db is not None else {}
    placed_serials = {p["serial"]: pos for pos, p in placed.items() if p.get("serial")}
    summary = summary_macs((inv_dir / "rack_summary.md").read_text()
                           if (inv_dir / "rack_summary.md").is_file() else "")
    named = {}
    for link in sorted(inv_dir.iterdir()):
        parsed = parse_name(link.name)
        if parsed and link.is_symlink():
            named[link.name] = (parsed, link.resolve().parent)
    by_dir: dict[Path, list[str]] = {}
    for name, (_, post) in named.items():
        by_dir.setdefault(post, []).append(name)

    plan = SeedPlan()
    for name, ((pos, role), post) in named.items():
        if pos not in slots:
            plan.skips.append((name, f"not a slot of this rack: {pos}"))
            continue
        sharing = by_dir[post]
        if len(sharing) > 1:
            mac = post.name.removeprefix("post-")
            owner = [n for n in sharing if summary.get(n) == mac]
            if len(owner) != 1 or owner[0] != name:
                win = named[owner[0]][0][0] if len(owner) == 1 else None
                plan.skips.append((name, f"inventory link collides with {win}" if win
                                   else "inventory link shared, no owner in rack_summary.md"))
                continue
        if not post.is_dir():
            plan.skips.append((name, "no inventory dir"))
            continue
        lldp_f = post / "latest" / "lldpcli-show-neigh.txt"
        lldp = parse_lldp(lldp_f.read_text()) if lldp_f.is_file() else None
        if lldp is None:
            plan.skips.append((name, "no lldp"))
            continue
        if lldp[0] != RACK_SWITCH:
            plan.skips.append((name, f"neighbour {lldp[0]}, not {RACK_SWITCH}"))
            continue
        if pos in placed:
            plan.skips.append((name, "already placed"))
            continue
        try:
            text = run_macinv(post)
        except RuntimeError as e:
            plan.skips.append((name, f"macinv failed: {e}"))
            continue
        m = parse_macinv(text)
        if not m["serial"]:                 # never place a blank serial
            plan.skips.append((name, "no serial in macinv"))
            continue
        if m["serial"] and m["serial"] in placed_serials:
            plan.skips.append((name, f"serial {m['serial']} already placed at "
                                     f"{placed_serials[m['serial']]}"))
            continue
        when = m["collected_at"] or datetime.fromtimestamp(post.stat().st_mtime).isoformat()
        plan.places.append({
            "pos": pos, "name": name, "role": role, "serial": m["serial"],
            "product": m["product"], "family": m["family"], "switch": SWITCH_ID,
            "port": lldp[1], "lane": lldp[2], "host_mac": post.name.removeprefix("post-"),
            "bmc_mac": m["bmc_mac"] or summary.get(f"{name}-bmc"),
            "who": f"inventory-{when[:7]}", "collected_at": when,
            "macinv_text": text, "post_dir": str(post),
            "deviation": deviation(g.device(pos), {"family": m["family"]})})
        placed_serials[m["serial"]] = pos
    return plan


def apply_seed(db, order_dir: Path, plan: SeedPlan) -> dict:
    """Place each planned node, store its macinv text as an IMPORTED inventory run, log
    each skip as an order event. -> {placed, skipped, deviations {pos: text}}."""
    order_dir = Path(order_dir)
    out = {"placed": [], "skipped": [], "deviations": {}}
    placed = db.placements()
    logged = {e["text"] for e in db.events_all()}
    for p in plan.places:
        if p["pos"] in placed:
            continue
        db.place(p["pos"], serial=p["serial"], product=p["product"], family=p["family"],
                 switch=p["switch"], port=p["port"], lane=p["lane"], host_mac=p["host_mac"],
                 bmc_mac=p["bmc_mac"], who=p["who"])
        # artifacts/<pos>/<run>/<stage>/<name>.txt: the only shape the server serves
        rel = Path("artifacts") / p["pos"] / p["who"] / INVENTORY_RUNG / f"{INVENTORY_ART}.txt"
        (order_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        (order_dir / rel).write_text(p["macinv_text"])
        db.add_imported_run(p["pos"], stage="qualify", rung=INVENTORY_RUNG,
                            detail={"source": f"macinv -v -d {p['post_dir']}",
                                    "collected_at": p["collected_at"], "name": p["name"]},
                            artifacts={INVENTORY_ART: str(rel)}, at=p["collected_at"])
        out["placed"].append(p["pos"])
        if p["deviation"]:
            out["deviations"][p["pos"]] = p["deviation"]
    for name, why in plan.skips:
        out["skipped"].append((name, why))
        text = f"inventory: {name} not placed: {why}"
        if why != "already placed" and text not in logged:      # a re-run logs nothing new
            db.add_event("seed", text)
            logged.add(text)
    return out


def run_macinv(macinv: str):
    """The real `macinv -v -d <post dir>` runner (stdout + stderr: the collection-time line)."""
    def run(post_dir) -> str:
        r = subprocess.run([macinv, "-v", "-d", str(post_dir)], capture_output=True, text=True,
                           timeout=120)
        if r.returncode:
            raise RuntimeError((r.stderr or r.stdout or f"exit {r.returncode}").strip()[:200])
        return (r.stdout or "") + (r.stderr or "")
    return run
