// flax_post/web/static/app.js — petite-vue app for the post rack console.
// Renders the prototype layout (docs/post-ui-prototype.html) from the real
// /api/v1/blades feed. Discover = violet; grey = empty/unknown.
import { fetchBlades, fetchProfiles, saveSettings, postPower, postIdentify, fetchInventory,
         fetchArtifacts, fetchArtifact, fetchStep, postAssign, fetchOrders, postOrderLabels,
         fetchFinishPreview, postFinish, postRack, postDeployRetry } from '/web-static/api.js';

// firmware phases (post_state fw_bmc/fw_bios/fw_nic 'phase') during which a
// power-off must be blocked -- mirrors flax_post/actions.py FW_ACTIVE.
const FW_ACTIVE_PHASES = ['checking', 'flashing', 'monitoring', 'activating'];

const COL = { L: 0, C: 1, R: 2, A: 0, B: 1, D: 3, full: 0 };
const COLNAME = { L: 'Left', C: 'Center', R: 'Right', A: 'A', B: 'B', D: 'D', full: '' };
const RGB = { discover: '163,113,247', firmware: '88,166,255', qualify: '210,153,34', done: '63,185,80', fault: '248,81,73' };
const REFRESH_MS = 15000;

const real = (slots) => slots.filter((s) => !s.empty);

// The header context as a form: {order_no, sales, customer, population}, '' for none.
const HDR_KEYS = ['order_no', 'sales', 'customer', 'population'];
const hdrOf = (s) => Object.fromEntries(HDR_KEYS.map((k) => [k, (s && s[k]) || '']));
const hdrSame = (a, b) => HDR_KEYS.every((k) => (a[k] || '') === (b[k] || ''));

// groupColor() memo: distinct-value -> color-index map, computed once per
// (section-array, keyField). Keyed by the section array's identity (each
// inventory fetch produces fresh arrays; petite-vue hands out a stable
// reactive proxy per underlying array, so the key is stable within one inv
// and old entries drop out via the WeakMap when a new inv replaces them).
const GRP_CACHE = new WeakMap();
function groupIndex(section, keyField, value) {
  let byField = GRP_CACHE.get(section);
  if (!byField) { byField = {}; GRP_CACHE.set(section, byField); }
  let map = byField[keyField];
  if (!map) {
    map = new Map(); let i = 0;
    for (const row of section) { const v = row[keyField]; if (!map.has(v)) map.set(v, i++); }
    byField[keyField] = map;
  }
  const idx = map.get(value);
  return idx == null ? 0 : idx % 9;
}

function buildGroups(slots, fixtures) {
  const byG = {};
  for (const s of slots) { (byG[s.group] ??= {}); ((byG[s.group])[s.ou] ??= []).push(s); }
  const groups = Object.keys(byG).map(Number).map((g) => {
    const ous = Object.keys(byG[g]).map(Number).sort((a, b) => b - a);
    // a row is as wide as its geometry width (a 4U BC is two half-width IOM slots)
    // and as tall as its height (2U = one tile height)
    const rows = ous.map((ou) => {
      let cells = byG[g][ou].slice().sort((a, b) => COL[a.col] - COL[b.col]);
      const width = Math.max(...cells.map((c) => c.width || 3));
      // a JBOD whose second IOM is not cabled: name the ghost after its sibling
      if (width === 2) {
        const named = cells.find((c) => /IOM\d$/.test(c.label || ''));
        cells = cells.map((c) => (!c.port && !c.label && named)
          ? { ...c, label: named.label.replace(/IOM\d$/, c.col === 'L' ? 'IOM1' : 'IOM2') + ' · no IOM' } : c);
      }
      const height = Math.max(...cells.map((c) => c.height || 2));
      return { ou, cells, width, height, label: `${ou}`,
               style: `grid-template-columns:46px repeat(${width},1fr)` };
    });
    const cols = byG[g][ous[0]].map((c) => COLNAME[c.col] || c.col);
    const lo = ous[ous.length - 1];
    const top = Math.max(...rows.map((r) => r.ou + r.height - 1));
    return { kind: 'group', key: `g${g}`, gid: g, lo, top, range: `${top}–${lo}`, colHeads: cols, rows,
             headStyle: `grid-template-columns:46px repeat(${rows[0].width},1fr)` };
  });
  // the physical elevation, top OU first: slot groups, rack fixtures (switch, power
  // shelves) and the empty spans between them, so the view reads like the rack
  const blocks = groups.concat((fixtures || []).map((f, i) => ({
    kind: 'fixture', key: `f${i}`, lo: f.ou, top: f.ou + (f.height || 1) - 1, label: f.label,
    detail: f.detail || '', fkind: f.kind || 'switch' })));
  if (!blocks.length) return blocks;
  blocks.sort((a, b) => b.top - a.top);
  // an empty span is drawn to scale as rows of empty 2U slots (a 1U remainder last),
  // three across, so the elevation keeps the rack's real proportions
  const gap = (lo, top) => {
    const rows = [];
    for (let t = top; t >= lo;) {
      const h = t - lo + 1 >= 2 ? 2 : 1;
      rows.push({ ou: t - h + 1, h, cells: [1, 2, 3] });
      t -= h;
    }
    return { kind: 'gap', key: `gap${lo}`, lo, top, range: lo === top ? `${top}` : `${top}–${lo}`, rows };
  };
  const out = [];
  let next = blocks[0].top;            // the highest OU not yet accounted for
  for (const b of blocks) {
    if (b.top < next) out.push(gap(b.top + 1, next));
    out.push(b);
    next = Math.min(next, b.lo - 1);
  }
  if (next >= 1) out.push(gap(1, next));
  return out;
}

// one OU of elevation (a 2U row is 2 OU tall, gap included; see --ou in rack.css)
const ouHeight = (h) => `min-height:calc(var(--ou) * ${h || 2} - .5rem)`;

function App() {
  const boot = window.BOOT || {};
  return {
    boot,
    site: boot.site || 'Post',
    phases: boot.phases || ['Discover', 'Firmware', 'Qualify', 'Done'],
    slots: [], racks: {}, profiles: [],
    // header context: `hdr` is the form, `hdrSaved` the server's last context.
    // Nothing saves until Set; a poll never overwrites a dirty form.
    hdr: hdrOf(boot), hdrSaved: hdrOf(boot), hdrElsewhere: false, hdrMsg: null,
    openOrders: [],
    // every order's record (finished included): {order_no: {sales, customer, population, finished_at}}
    orderIndex: {},
    // the drawer's per-node order assignment form (prefilled on open)
    // the drawer's per-node override: order + population only. Sales/customer
    // belong to the ORDER: shown read-only, edited for the whole order.
    asg: { order: '', population: '' }, asgMsg: null,
    asgLabels: { edit: false, sales: '', customer: '' },
    fin: { order: '', customer: '', sales: '', preview: null, msg: null, busy: false }, finishedOrder: null,
    finRack: { order: '', sales: '', rack_index: 1, rack_sn: '', template: 'ocp-48-3x16', paste: '', preview: null, msg: null, busy: false },
    settingsAt: boot.settings_at || null,
    // header connection dot: did the LAST poll of the server answer (null =
    // none has finished yet: grey, never a red flash on page load). The build
    // this page was rendered by is always shown beside it.
    live: null,
    activeSwitch: '', sel: null, modal: null, filter: null, q: '',
    pwrChoice: null, pwrConfirm: false, idntMode: 'on', popProfile: '', solHeld: false,
    solHolder: null, solClientId: null, solLog: [], solIdle: null,
    // inventory (INV/POP): fetched on-demand for the SELECTED blade, not
    // precomputed per tile. invPort/invProfile track what `inv` was fetched
    // for, so loadInv() can no-op when neither the port nor the profile
    // changed (never refetch the run's inventory from the 15s poll).
    inv: null, invPort: null, invProfile: '', invLoading: false, actionMsg: null,
    artifacts: null, artLoading: false,
    // the step modal's evidence block (/api/v1/step): status, headline, rows, notes
    stepInfo: null, stepLoading: false,

    // ---- data ----
    async mounted() {
      document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && this.modal) this.closeModal(); });
      this.profiles = await fetchProfiles(); await this.refresh(); setInterval(() => this.refresh(), REFRESH_MS);
    },
    // 15s poll of /api/v1/blades. Deliberately does NOT touch `inv` — the
    // artifact read is not free, so the cached inventory for `sel.port` stays put;
    // loadInv() is the only path that (re)fetches it.
    async refresh() {
      try {
        const d = await fetchBlades();
        this.slots = d.slots || []; this.racks = d.racks || {};
        if (this.sel) this.sel = this.slots.find((s) => s.port === this.sel.port) || null;
        if (d.settings) this.applySettings(d.settings);
        try { this.applyOrders((await fetchOrders(true)).orders || []); } catch (e) { /* keep last */ }
        this.live = true;
        this.checkVersion(d.version);
      } catch (e) { this.live = false; console.error(e); }
    },
    // A deploy must reach every open browser, not only the next page load: the
    // poll carries the server's build and a page rendered by another one
    // reloads itself. Held while a modal is open (a SOL console must not be
    // dropped) or a field has focus; the next poll retries. One reload per
    // server build per tab, so a page that still disagrees cannot loop.
    checkVersion(v) {
      if (!v || !this.boot.version || v === this.boot.version) return;
      const a = document.activeElement;
      if (this.modal || this.hdrDirty() || (a && ['INPUT', 'TEXTAREA', 'SELECT'].includes(a.tagName))) return;
      try {
        if (sessionStorage.getItem('post-reloaded-for') === v) return;
        sessionStorage.setItem('post-reloaded-for', v);
      } catch (e) { /* no storage: reload anyway */ }
      location.reload();
    },
    // The server's operator context fills the header form unless the form
    // is dirty (an unsaved edit): then only hdrSaved moves, and a context that
    // changed underneath (Set in another browser) shows "changed elsewhere".
    // Set in browser A, visible in browser B within one poll.
    applySettings(s) {
      const srv = hdrOf(s);
      if (this.hdrDirty()) {
        const old = this.hdrSaved;
        if (!hdrSame(srv, old)) {
          // Same order on both sides: fields this operator has not touched
          // follow the server, so a later Set cannot revert another browser's
          // edit. If either side moved the order, keep the form and only warn.
          if (srv.order_no === old.order_no && this.hdr.order_no === old.order_no) {
            for (const k of HDR_KEYS) if ((this.hdr[k] || '') === (old[k] || '')) this.hdr[k] = srv[k];
          }
          this.hdrElsewhere = true;
        }
        this.hdrSaved = srv;
      } else {
        this.hdrSaved = srv; this.hdr = { ...srv }; this.hdrElsewhere = false;
      }
      this.settingsAt = s.updated_at || null;
    },
    applyOrders(rows) {
      const idx = {};
      for (const o of rows) idx[o.order_no] = o;
      this.orderIndex = idx;
      this.openOrders = rows.filter((o) => !o.finished_at);
    },
    orderRec(o) { return this.orderIndex[(o || '').trim()] || null; },
    hdrDirty() { return !hdrSame(this.hdr, this.hdrSaved); },
    // Order picked/typed: the other three come from THAT order's record (blank
    // for an order with none) -- never carried over from the previous order.
    onHdrOrder() {
      const r = this.orderRec(this.hdr.order_no) || {};
      this.hdr.sales = r.sales || ''; this.hdr.customer = r.customer || '';
      this.hdr.population = r.population || '';
    },
    reopenNote(o) {
      const r = this.orderRec(o);
      return r && r.finished_at ? `${o.trim()} is finished — Set reopens it` : '';
    },
    settingsAtText() {
      if (!this.settingsAt) return '';
      const d = new Date(this.settingsAt); return isNaN(d) ? '' : 'set ' + d.toLocaleString();
    },

    get rackList() { return Object.entries(this.racks).map(([sw, r]) => ({ switch: sw, label: r.label })); },
    get visible() { return this.activeSwitch ? this.slots.filter((s) => s.switch === this.activeSwitch) : this.slots; },
    get groups() {
      const sw = this.activeSwitch || Object.keys(this.racks)[0];
      return buildGroups(this.visible, ((this.racks || {})[sw] || {}).fixtures || []);
    },
    get counts() {
      const b = real(this.visible), n = (f) => b.filter((x) => this.inFilter(x, f)).length;
      return { discover: n('discover'), firmware: n('firmware'), qualify: n('qualify'), done: n('done'),
               alert: n('alert') };
    },
    // The ONE predicate behind a summary button: what it counts is exactly what
    // it highlights. A blade belongs to the server's chip_phase: the earliest
    // phase with a fault (a not-clean pass goes to its first hole), else the
    // phase the ladder reached. Not b.phase -- the ladder runs on past a
    // problem, so DONE counted 11 with 5 clean (2026-10-03). The fault itself
    // is the tile's red dot (phaseKey), never a reason to leave every button.
    inFilter(b, f) {
      if (!b || b.empty) return false;
      if (f === 'alert') return !!(this.hasSel(b) || (b.alerts && b.alerts.length));
      return (b.chip_phase || b.phase || '').toLowerCase() === f;
    },
    get matchCount() { return real(this.visible).filter((b) => this.matches(b)).length; },

    // ---- phase / step helpers (null-safe: petite-vue may evaluate during teardown) ----
    pidx(b) { return b ? Math.max(0, this.phases.indexOf(b.phase)) : 0; },
    faulted(b) { const s = b && b.steps && b.steps[b.phase]; return !!s && Object.values(s).includes('fault'); },
    phaseKey(b) { return !b ? 'grey' : this.faulted(b) ? 'fault' : (b.phase || 'discover').toLowerCase(); },
    // One phase's colour comes ONLY from that phase's own steps (ruling
    // 2026-09-12): red on any fault, green only when every step is done or
    // skipped, amber while it is the phase in flight, grey otherwise. A phase
    // to the left of the current one is NOT green by position — a latched
    // pass with holes in Discover reads grey there, never green.
    phaseState(b, phaseName) {
      const v = Object.values((b && b.steps && b.steps[phaseName]) || {});
      if (v.includes('fault')) return 'fault';
      if (v.length > 0 && v.every((x) => x === 'done' || x === 'skip')) return 'done';
      return (b && this.phases.indexOf(phaseName) === this.pidx(b)) ? 'cur' : '';
    },
    phaseSegs(b) { return this.phases.map((p) => this.phaseState(b, p)); },
    stepSegs(b) {
      const s = (b.steps && b.steps[b.phase]) || {};
      // a skipped step fills its segment like a done one: it completes the phase
      return Object.values(s).map((st) => (st === 'done' || st === 'skip') ? 'done' : st === 'cur' ? 'cur' : st === 'fault' ? 'fault' : '');
    },
    // flag: a PASSED step with a label (blade record step_flags, e.g. fio drives
    // outside their range). Its state stays 'done' for every phase / counter /
    // segment helper; only the step row, the modal and the tile marker read it.
    stepEntries(b, phaseName) { const s = (b && b.steps && b.steps[phaseName]) || {}; return Object.keys(s).map((k) => ({ name: k, state: s[k], flag: s[k] === 'done' && !!this.stepFlag(b, k) })); },
    phaseDot(b, phaseName) {
      const st = this.phaseState(b, phaseName);
      return st === 'done' ? 'done' : st === 'fault' ? 'fault' : st === 'cur' ? this.phaseKey(b) : 'grey';
    },
    phasePct(b, phaseName) {
      const s = (b && b.steps && b.steps[phaseName]) || {}; const v = Object.values(s);
      if (!v.length) return ''; const done = v.filter((x) => x === 'done' || x === 'skip').length;
      return done === v.length ? '✓' : `${done}/${v.length}`;
    },
    stepFlag(b, name) { return (b && b.step_flags && b.step_flags[name]) || ''; },
    tileFlagTitle(b) {
      const f = (b && b.step_flags) || {};
      return Object.keys(f).map((k) => 'flagged (passed): ' + k + ' · ' + f[k]).join('\n');
    },
    stepIcon(st) { return { done: '✓', cur: '◉', fault: '✕', pending: '·', skip: '–', unknown: '?' }[st] || '·'; },
    // the agent's skip reason for a Qualify step ('no storage' for fio on a
    // diskless blade), from the blade record's step_notes
    stepNote(b, name) { return (b && b.step_notes && b.step_notes[name]) || ''; },
    // the ladder's timing fault (or skipped-markers note) for a step: modal only
    faultNote(b, name) { return (b && b.fault_notes && b.fault_notes[name]) || ''; },
    _ladderSteps: ['power-on', 'tftp-seen', 'ipxe-seen', 'live-iso-seen', 'host-leased', 'host-pinged', 'host-ssh', 'bmc-ready', 'agent-reachable', 'bmc-updated', 'bios-updated', 'mlx-updated'],
    // the slot ladder as the step modal shows it: rung + clock + budget, each
    // boot mark with its offset from power-on, the skipped note, the fault
    // The ladder timeline as table rows (ruling 2026-09-12: it is everywhere,
    // so it must read at a glance): time of event | since power-on | event |
    // extra. Chronological; the rung the ladder is on NOW is the last row.
    ladderRows(b, name) {
      const v = b && b.ladder_view; if (!v || !v.rung || !this._ladderSteps.includes(name)) return [];
      const now = Date.now() / 1000;
      const t = (x) => x ? new Date(x * 1000).toLocaleTimeString() : '';
      const dur = (s) => { s = Math.max(0, Math.round(s)); return s >= 60 ? Math.floor(s / 60) + 'm ' + String(s % 60).padStart(2, '0') + 's' : s + 's'; };
      const since = (x) => (x && v.power_on_at) ? '+' + dur(x - v.power_on_at) : '';
      const rows = [];
      if (v.power_on_at) rows.push({ t: t(v.power_on_at), since: '+0s', event: 'power-on', extra: (b.ladder && b.ladder.human_power_on) ? 'by operator' : 'by the engine' });
      const names = { tftp: 'TFTP request seen', ipxe: 'iPXE script fetched', iso: 'live ISO fetched', ping: 'host answered ping', ssh: 'host answered ssh', bmcready: 'BMC answered a data read' };
      const marks = Object.entries(v.marks || {}).filter(([k, x]) => names[k] && x).sort((a, c) => a[1] - c[1]);
      for (const [k, x] of marks) rows.push({ t: t(x), since: since(x), event: names[k], extra: '' });
      if (v.skipped) rows.push({ t: '', since: '', event: 'boot markers not observed', extra: v.skipped });
      if (v.fault) rows.push({ t: t(v.fault.at), since: since(v.fault.at), event: '\u2715 ' + v.fault.rung, extra: v.fault.reason, cls: 'fault' });
      rows.push({ t: t(v.since), since: since(v.since), event: 'rung now: ' + v.rung,
                  extra: (v.rung === 'done' ? 'done since ' : 'for ') + dur(now - (v.since || now)) + (v.budget_s ? ', budget ' + v.budget_s + 's' : ''), cls: 'now' });
      return rows;
    },

    // ---- tile presentation (null-safe) ----
    colName(b) { return b ? (COLNAME[b.col] || b.col) : ''; },
    wattCls(b) { return (b.power_on === 'on') ? 'on' : (b.power_on === 'off') ? 'off' : 'unk'; },
    tilePwr(b) { return b.watts || '—'; },
    fwText(b) {
      const s = b && b.fw && b.fw.bmc;
      if (!s || !s.phase) return 'not evaluated';
      const cur = s.current || '—', tgt = s.target || '—';
      return cur === tgt ? cur : (cur + ' → ' + tgt);
    },
    fwCls(b) {
      const s = b && b.fw && b.fw.bmc;
      return s && s.ver_class ? s.ver_class : 'ver-na';
    },
    dotCls(b) { return b.empty ? 'grey' : this.phaseKey(b); },
    wrapCls(b) {
      const cl = [];
      if (b.empty) return 'empty';
      if (this.sel && this.sel.port === b.port) cl.push('active');
      if (this.q) { this.matches(b) ? cl.push('match') : cl.push('faded'); }
      else if (this.filter) {
        if (!this.inFilter(b, this.filter)) cl.push('faded');
      }
      return cl.join(' ');
    },
    // every tile is as tall as its slot (2U node, 4U BC IOM) at the rack's OU scale
    tileStyle(b) {
      const sel = (!b.empty && this.sel && this.sel.port === b.port) ? `;background:rgba(${RGB[this.phaseKey(b)] || RGB.discover},.16)` : '';
      return ouHeight(b.height) + sel;
    },
    ouHeight,
    // a half-width slot is one IOM of a BC JBOD (rackpost's JBOD01 IOM1 · side A)
    tileName(b) {
      if (b.label) return b.port ? `${b.label} · ${b.port}` : b.label;
      return b.port || (b.width === 2 ? 'no IOM' : '');
    },
    iomSide(b) { return b.width === 2 ? (b.col === 'L' ? 'side A' : 'side B') : ''; },

    // ---- filter + search ----
    toggle(f) { this.filter = this.filter === f ? null : f; },
    matches(b) {
      const q = this.q.trim().toLowerCase(); if (!q) return false;
      return [b.serial, b.bmc_mac, b.host_mac, ...(b.macs_seen || [])].some((v) => v && v.toLowerCase().includes(q));
    },

    // ---- detail panel ----
    open(b) {
      if (!b || b.empty) return;
      const closing = this.sel && this.sel.port === b.port;
      this.closeModal();
      // Reset the whole inventory/POP context on every open/close/switch so a
      // non-default profile picked in one blade's POP modal never carries into
      // the next blade's background fetch (would skew its POP button color /
      // verdict with no UI indicator). popProfile back to '' => fetch-on-open
      // uses the blade's own default (order-level) profile.
      this.inv = null; this.invPort = null; this.invProfile = ''; this.popProfile = ''; this.actionMsg = null;
      if (closing) { this.sel = null; return; }
      this.sel = b;
      this.prefillAsg(b);
      this.loadInv();
    },
    statusText(s) { if (!s) return ''; return this.faulted(s) ? `fault · ${s.step || ''}` : `${s.phase}${s.step ? ' · ' + s.step : ''}`; },
    statusStyle(s) { const c = RGB[this.phaseKey(s)] || RGB.discover; return `background:rgba(${c},.15);color:rgb(${c})`; },
    hasSel(b) { return !!(b && b.sel && b.sel.length); },
    hasSdr(b) { return !!(b && b.sdr && Object.keys(b.sdr).length); },
    // one event per line, prefixed with its timestamp — readable for a 70-event SEL
    selLines(b) { return this.hasSel(b) ? b.sel.map((e) => [e.ts, e.event].filter(Boolean).join('  ')).join('\n') : ''; },
    // POP button color reads the verdict fetched into `this.inv` for the
    // SELECTED blade (the per-tile `b.pop` producer field was dropped; there
    // is only ever one selected blade, so no blade arg) -- grey until inv is
    // loaded / if the blade has no inventory capture yet.
    popBtnCls() { const st = this.inv && this.inv.present && this.inv.pop && this.inv.pop.state; return st === 'green' ? 'on' : st === 'red' ? 'bad' : 'unk'; },
    // INV button: red when a blocked part is installed (blocklist), like a failed POP
    invBtnCls() { return (this.inv && this.inv.blocked && this.inv.blocked.length) ? 'bad' : ''; },
    // a memory row matching a blocked DIMM (by slot when the run's dimmsum
    // judged it, else by serial+part) renders in error red
    dimmBlocked(m) {
      const bl = (this.inv && this.inv.blocked) || [];
      return bl.some((b) => (b.slot && m.slot && b.slot === m.slot) || (b.serial && b.part && b.serial === m.serial && b.part === m.part));
    },

    // ---- inventory (INV/POP) fetch lifecycle ----
    flashActive(b) {
      return !!(b && b.fw && ['bmc', 'bios', 'nic'].some((k) => b.fw[k] && FW_ACTIVE_PHASES.includes(b.fw[k].phase)));
    },
    async loadInv() {
      if (!this.sel) return;
      const port = this.sel.port, profile = this.popProfile || '';
      if (this.invPort === port && this.invProfile === profile) return;   // no-op: nothing changed
      this.invLoading = true;
      try {
        this.inv = await fetchInventory(port, profile);
        this.invPort = port; this.invProfile = profile;
      } catch (e) {
        console.error(e);
        this.inv = { present: false, error: 'fetch failed' };
      } finally {
        this.invLoading = false;
      }
    },
    // per-row color-index (grp-0..grp-8, cycling) by distinct value of
    // keyField within `section` -- identical components share a color,
    // mismatches stand out (triage's RenderParts idiom). The distinct-value
    // scan is memoized per (section, keyField) in GRP_CACHE, so this is an
    // O(1) map lookup per row rather than an O(n) rescan.
    groupColor(section, keyField, value) {
      return 'grp-' + (section ? groupIndex(section, keyField, value) : 0);
    },

    // ---- modals ----
    openModal(kind) {
      if (!this.sel) return;
      // any modal switch (incl. re-opening 'sol' itself) tears down a live
      // SOL socket first -- the action buttons stay reachable while a modal
      // is open, so PWR/INV/etc. can be clicked straight over an open SOL
      // console without going through closeModal()'s modal=null path.
      if (window.SolConsole) window.SolConsole.close();
      this._stopSolIdle();
      this.modal = { kind };
      this.actionMsg = null;
      if (kind === 'idnt') this.idntMode = 'on';
      if (kind === 'pop') { this.popProfile = ''; this.loadInv(); }
      if (kind === 'inv') this.loadInv();
      if (kind === 'pwr') { this.pwrChoice = null; this.pwrConfirm = false; }
      if (kind === 'sol') { this.solLog = []; this._openSol(this.sel.bmc_ip); }
      if (kind === 'sdr') this.loadArtifacts(['sdr-pre', 'sdr-post']);
    },
    // Qualify steps and the SDR modal read the captured evidence for the
    // blade's current run: list the artifacts for the stage(s), then fetch
    // each body. Digests first (they are the short, human-readable ones).
    async loadArtifacts(stages) {
      this.artifacts = null; this.artLoading = true;
      const port = this.sel && this.sel.port;
      if (!port) { this.artLoading = false; return; }
      try {
        const out = [];
        for (const stage of stages) {
          const list = await fetchArtifacts(port, stage);
          list.sort((a, b) => (a.kind === 'digest' ? 0 : 1) - (b.kind === 'digest' ? 0 : 1));
          for (const a of list) {
            const content = await fetchArtifact(port, stage, a.name);
            out.push({ ...a, content: content == null ? '' : content });
          }
        }
        this.artifacts = out;
      } catch (e) { console.error(e); this.artifacts = []; }
      finally { this.artLoading = false; }
    },
    // (Re)connect the SOL console to `ip`, reusing the modal's terminal ref.
    // Used by both openModal('sol') and solRelaunch()'s reconnect path.
    _openSol(ip) {
      this.solHeld = false; this.solHolder = null; this.solClientId = null;
      // $refs for the modal's v-if body aren't attached until petite-vue's
      // reactive DOM flush (a microtask) runs after this handler returns;
      // queue the SolConsole.open() one microtask behind it.
      queueMicrotask(() => {
        if (!window.SolConsole || !this.modal || this.modal.kind !== 'sol') return;
        window.SolConsole.open(this.$refs.solTerm, null, ip, {
          onLock: (holder, held) => { this.solHolder = holder; this.solHeld = held; },
          onEvent: (m) => { this.solLog.unshift(m); if (this.solLog.length > 200) this.solLog.pop(); },
          onClient: (sid) => { this.solClientId = sid; },
        });
        // "last console byte N s ago": a stale BMC-side SOL looks exactly like
        // an idle console; this makes the difference visible
        this._solIdleTimer = setInterval(() => { this.solIdle = window.SolConsole ? window.SolConsole.idleSeconds() : null; }, 1000);
      });
    },
    _stopSolIdle() { if (this._solIdleTimer) { clearInterval(this._solIdleTimer); this._solIdleTimer = null; } this.solIdle = null; },
    closeModal() {
      // Closing must never depend on anything else succeeding: the modal
      // goes away first, the SOL teardown is best-effort (an operator could
      // only reload the page when a step modal would not close, 2026-09-12).
      this.modal = null; this.artifacts = null; this.stepInfo = null;
      try { if (window.SolConsole) window.SolConsole.close(); } catch (e) { console.error(e); }
      try { this._stopSolIdle(); } catch (e) { console.error(e); }
      this.solLog = []; this.solHolder = null; this.solClientId = null;
    },
    // SDR dump -> rows whose status column is neither ok nor ns (the
    // lower/upper (non-)critical threshold crossings an operator must see),
    // parsed from `name | id | status | reading` lines.
    sdrAttention(content) {
      const out = [];
      for (const line of (content || '').split('\n')) {
        const f = line.split('|').map((x) => x.trim());
        if (f.length < 4) continue;
        const st = f[2].toLowerCase();
        if (!st || st === 'ok' || st === 'ns') continue;
        out.push({ name: f[0], st, cls: /cr/.test(st) ? 'cr' : 'nc', reading: f.slice(3).join(' | ') });
      }
      return out;
    },
    isSdr(a) { return a && (a.stage === 'sdr-pre' || a.stage === 'sdr-post'); },
    toggleArt(a) { a.open = !a.open; },
    solLockState() { return !this.solHolder ? 'request' : this.solHeld ? 'release' : 'requestRelease'; },
    solLockLabel() {
      return { request: 'Request Lock', release: 'Release Lock', requestRelease: 'Request Lock Release' }[this.solLockState()];
    },
    solLock() {
      if (!window.SolConsole) return;
      const state = this.solLockState();
      if (state === 'request') window.SolConsole.lock();
      else if (state === 'release') window.SolConsole.unlock();
      else window.SolConsole.requestRelease();
    },
    solRelaunch() {
      if (!window.SolConsole) return;
      // The detail panel's sel.bmc_ip is kept current by the 15s poll. If it has
      // changed since the modal opened (device re-addressed / corrected ip / a
      // different MAC now at this slot), reconnect the client to the new ip —
      // Relaunch behaves like re-clicking SOL. If the ip is unchanged, ask the
      // server to respawn the session (recover a wedged SOL / reset the lock).
      const ip = this.sel && this.sel.bmc_ip;
      if (ip && ip !== window.SolConsole.currentIp()) {
        this.solLog.unshift(new Date().toLocaleTimeString() + '  reconnecting to ' + ip);
        this._openSol(ip);
      } else {
        window.SolConsole.relaunch();
      }
    },
    async doPower() {
      if (!this.sel || !this.pwrChoice) return;
      const { port } = this.sel, action = this.pwrChoice;
      try {
        const res = await postPower(port, action);
        if (res.ok) this.actionMsg = `power ${res.action} ok`;
        else if (res.blocked) this.actionMsg = res.reason || 'power-off blocked';
        else this.actionMsg = res.reason || res.output || `power ${action} failed`;
      } catch (e) {
        console.error(e);
        this.actionMsg = 'power request failed';
      }
      this.pwrConfirm = false;
      await this.refresh();
    },
    async doIdent() {
      if (!this.sel) return;
      try {
        const res = await postIdentify(this.sel.port, this.idntMode);
        this.actionMsg = res.ok ? `identify ${res.mode} ok` : (res.reason || res.output || 'identify failed');
      } catch (e) {
        console.error(e);
        this.actionMsg = 'identify request failed';
      }
    },
    openStep(phaseName, stepName) {
      this.modal = { kind: 'step', phase: phaseName, step: stepName };
      this.artifacts = null; this.stepInfo = null;
      this.loadStep(phaseName, stepName);
      if (phaseName === 'Qualify') this.loadArtifacts([stepName]);
      if (phaseName === 'Deploy') this.loadArtifacts([stepName.startsWith('deploy-') ? stepName : 'deploy-' + stepName]);
    },
    deployFailed() {
      const s = this.sel && this.sel.steps && this.sel.steps.Deploy;
      return !!(this.sel && this.sel.phase === 'Deploy' && s && Object.values(s).includes('fault'));
    },
    async doDeployRetry(mode) {
      if (!this.sel) return;
      try {
        const res = await postDeployRetry(this.sel.port, mode);
        this.actionMsg = res.ok ? `deploy ${mode} requested` : (res.reason || `deploy ${mode} failed`);
      } catch (e) {
        console.error(e);
        this.actionMsg = 'deploy retry request failed';
      }
      await this.refresh();
    },
    async loadStep(phaseName, stepName) {
      const port = this.sel && this.sel.port; if (!port) return;
      this.stepLoading = true;
      try { this.stepInfo = await fetchStep(port, phaseName, stepName); }
      catch (e) { console.error(e); this.stepInfo = null; }
      finally { this.stepLoading = false; }
    },
    // raw artifacts over this size start collapsed (lspci -vv is 240 KB)
    artBig(a) { return (a.kind !== 'digest') && ((a.content || '').length > 4000); },
    stepWord(st) { return { done: 'passed', cur: 'in progress', pending: 'not reached', fault: 'failed', skip: 'skipped', unknown: 'no evidence' }[st] || st; },
    modalTitle() {
      const m = this.modal; if (!m) return ''; const id = this.sel ? (this.sel.serial || this.sel.port) : '';
      if (m.kind === 'finish') return `Finish order ${this.fin.order || ''}`;
      if (m.kind === 'finishRack') return `Finish rack — ${this.finRack.order || ''}`;
      if (m.kind === 'move') return `Move ${m.movers.length} node(s) to ${m.to || 'no order'}`;
      const names = { pwr: 'Power', sol: 'SOL console', inv: 'Inventory', pop: 'Population', idnt: 'Identify', sdr: 'SDR sensors', sel: 'SEL events', step: `${m.phase} · ${m.step}` };
      return `${names[m.kind] || m.kind} — ${id}`;
    },

    // ---- header Set (order + sales + customer + population, one POST) ----
    // Only the labels that differ from the chosen order's record are sent, so
    // Set onto a finished order (reopen) never clears its labels. An ORDER
    // change moves every present, unassigned node's open-order entries; the
    // server answers 409 with the movers + the values to set until confirmed.
    async setHeader(confirm) {
      const o = (this.hdr.order_no || '').trim();
      const rec = this.orderRec(o) || {};
      const body = { order_no: o || null };
      for (const k of ['sales', 'customer', 'population']) {
        const v = (this.hdr[k] || '').trim();
        if (v !== (rec[k] || '')) body[k] = v || null;
      }
      if (confirm) body.confirm = true;
      const r = await saveSettings(body);
      if (r.status === 409 && r.confirm) {
        if (window.SolConsole) window.SolConsole.close();
        this.modal = { kind: 'move', movers: r.confirm, to: o, set: r.set || null };
        return;
      }
      if (!r.ok) { this.hdrMsg = r.reason || ('error ' + r.status); return; }
      this.hdrMsg = null; this.hdrElsewhere = false;
      if (r.settings) { this.hdrSaved = hdrOf(r.settings); this.hdr = hdrOf(r.settings); }
      this.refresh();
    },
    cancelHeader() { this.hdr = { ...this.hdrSaved }; this.hdrElsewhere = false; this.hdrMsg = null; },
    async confirmMove() { this.modal = null; await this.setHeader(true); },
    cancelMove() { this.modal = null; },
    // ---- Finish order (archive one whole post order) ----
    async openFinish() {
      if (window.SolConsole) window.SolConsole.close();
      this.fin = { order: this.hdrSaved.order_no || ((this.openOrders[0] || {}).order_no || ''), customer: '', sales: '',
                   preview: null, msg: null, busy: false };
      this.modal = { kind: 'finish' };
      await this.loadFinish();
    },
    async loadFinish() {
      if (!this.fin.order) return;
      const p = await fetchFinishPreview(this.fin.order);
      this.fin.preview = p; this.fin.customer = p.customer || ''; this.fin.sales = p.sales || '';
    },
    async doFinish() {
      this.fin.busy = true;
      const r = await postFinish({ order_no: this.fin.order, customer: this.fin.customer,
                                   sales: this.fin.sales });
      this.fin.busy = false;
      this.fin.msg = r.ok ? `archived ${(r.archived || {}).devices || 0} node(s)` : (r.reason || ('error ' + r.status));
      if (r.ok) this.applyOrders((await fetchOrders(true)).orders || []);
      if (r.ok) { this.finishedOrder = this.fin.order; this.refresh(); }
    },
    // ---- Finish rack (archive one rack of an order under its rack serial) ----
    openFinishRack() {
      if (window.SolConsole) window.SolConsole.close();
      this.finRack = { order: this.hdrSaved.order_no || ((this.openOrders[0] || {}).order_no || ''),
                       sales: this.hdrSaved.sales || '', rack_index: 1, rack_sn: '', template: 'ocp-48-3x16',
                       paste: '', preview: null, msg: null, busy: false };
      this.modal = { kind: 'finishRack' };
    },
    rackBody() {
      const f = this.finRack;
      return { order: f.order, sales: f.sales, rack_index: parseInt(f.rack_index, 10) || 0,
               rack_sn: f.rack_sn, template: f.template, paste: f.paste };
    },
    async previewRack() {
      const f = this.finRack; f.busy = true; f.msg = null;
      const r = await postRack('rack-preview', this.rackBody());
      f.busy = false;
      if (!r.ok) { f.preview = null; f.msg = r.reason || ('error ' + r.status); return; }
      f.preview = r;
    },
    rackRows() {
      const p = this.finRack.preview; if (!p) return [];
      const by = {}; for (const s of p.slots) by[s.pos] = s;
      return p.elevation.rows.map(o => o === null ? { gap: true }
        : { ou: o, tiles: p.elevation.columns.map(c => by[String(o).padStart(2, '0') + c]).filter(Boolean) });
    },
    rackTileTitle(s) { return s.status === 'blocked' ? (s.why || '') : (s.status === 'done' ? (s.run_id || '') : ''); },
    rackBlocked() { return ((this.finRack.preview || {}).blockers || []).length; },
    async doFinishRack() {
      const f = this.finRack; f.busy = true;
      const r = await postRack('finish-rack', this.rackBody());
      f.busy = false;
      if (r.ok) {
        const a = r.archived || {}; const n = a.artifacts_not_stored || 0;
        f.msg = `archived ${a.devices || 0} devices` + (n ? ` · ${n} artifacts not stored` : '');
      } else if (r.blockers) {
        f.msg = `${r.blockers.length} blocked`;
        if (f.preview) {      // draw them into the grid the operator is looking at
          const why = {}; for (const b of r.blockers) why[b.pos] = b.why;
          f.preview = { ...f.preview, blockers: r.blockers,
            slots: f.preview.slots.map(s => (s.pos in why) ? { ...s, status: 'blocked', why: why[s.pos] } : s) };
        }
      }
      else f.msg = r.reason || ('error ' + r.status);
    },
    finWhen(t) { if (!t) return ''; const d = new Date(t * 1000); return isNaN(d) ? '' : d.toISOString().slice(0, 16).replace('T', ' '); },
    // ---- per-node order assignment (drawer) ----
    prefillAsg(b) {
      const own = b && b.order_source === 'node';
      this.asg = { order: own ? (b.order_no || '') : '', population: own ? (b.own_population || '') : '' };
      this.asgLabels = { edit: false, sales: '', customer: '' };
      this.asgMsg = null;
    },
    // what the drawer shows for the order in its Order field (the node's own
    // assignment, else the header's): that order's record
    asgOrder() { return (this.asg.order || '').trim() || (this.sel ? (this.sel.order_no || '') : ''); },
    asgRec() { return this.orderRec(this.asgOrder()) || {}; },
    asgPopDefault() {
      const p = this.asgRec().population;
      return p ? `order: ${p}` : `header: ${this.hdrSaved.population || '—'}`;
    },
    editOrderLabels() {
      const r = this.asgRec();
      this.asgLabels = { edit: true, sales: r.sales || '', customer: r.customer || '' };
    },
    async saveOrderLabels() {
      const order_no = this.asgOrder();
      if (!order_no) return;
      const r = await postOrderLabels({ order_no, sales: this.asgLabels.sales, customer: this.asgLabels.customer });
      if (!r.ok) { this.asgMsg = r.reason || ('error ' + r.status); return; }
      this.asgLabels.edit = false;
      this.asgMsg = r.finished ? 'labels saved — re-Finish to update the archive' : 'labels saved';
      // This browser's own save on the header's order: fold it into the header
      // (saved + any field the operator has not edited), so it is not
      // reported as "changed elsewhere" and a dirty form stays dirty only by
      // the operator's own edits.
      if (order_no === this.hdrSaved.order_no) {
        const old = this.hdrSaved;
        const now = { ...old, sales: (this.asgLabels.sales || '').trim(), customer: (this.asgLabels.customer || '').trim() };
        for (const k of ['sales', 'customer']) if ((this.hdr[k] || '') === (old[k] || '')) this.hdr[k] = now[k];
        this.hdrSaved = now;
      }
      this.refresh();
    },
    asgStatus(b) {
      if (!b) return '';
      return b.order_source === 'node' ? 'node' : (b.order_stale ? 'header (stale)' : 'header');
    },
    ordTitle(b) {
      if (b.order_stale) return 'assignment ignored: serial changed; following header';
      if (b.order_source === 'node') return `assigned ${b.assigned_at || ''}; header ${b.header_order_no || '—'}`;
      return `header order ${b.header_order_no || '—'}`;
    },
    async assignOrder() {
      if (!this.sel) return;
      const r = await postAssign({ port: this.sel.port, order_no: this.asg.order, population: this.asg.population });
      this.asgMsg = r.ok ? 'assigned' : (r.reason || ('error ' + r.status));
      this.refresh();
    },
    async useHeader() {
      if (!this.sel) return;
      const r = await postAssign({ port: this.sel.port, clear: true });
      this.asgMsg = r.ok ? 'header' : (r.reason || ('error ' + r.status));
      this.refresh();
    },
  };
}

function mount() {
  if (window.PetiteVue) { window.App = App; window.PetiteVue.createApp({ App }).mount('#app'); }
  else setTimeout(mount, 20);
}
mount();
