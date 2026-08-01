"""Local dashboard for the parlay engine — stdlib only, no new dependencies.

Run: python dashboard.py [port]     (default 8765)

Serves one page reading parlay_tickets.json / parlay_state.json /
parlay_log.csv from the working directory, so it can run alongside the
live engine or standalone after the fact. Auto-refreshes every 15s.
"""

import csv
import json
import os
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TICKETS_FILE = "parlay_tickets.json"
STATE_FILE = "parlay_state.json"
BANKROLL_FILE = "parlay_bankroll.json"
LOG_FILE = "parlay_log.csv"
LOG_TAIL = 40

CASHOUT_MULT, TRAIL_ARM_MULT, TRAIL_PCT = 4.0, 2.0, 0.30
DAILY_LOSS_LIMIT = 2.00


def _load(path, default):
    if os.path.exists(path):
        try:
            return json.load(open(path))
        except Exception:
            pass
    return default


def read_data():
    tickets = _load(TICKETS_FILE, [])
    state = _load(STATE_FILE, {})
    bank = _load(BANKROLL_FILE, {})
    log = []
    if os.path.exists(LOG_FILE):
        try:
            rows = list(csv.DictReader(open(LOG_FILE)))
            log = rows[-LOG_TAIL:][::-1]
        except Exception:
            pass

    today = datetime.now().strftime("%Y-%m-%d")
    day = (bank.get("days") or {}).get(today, {"staked": 0.0, "returned": 0.0})
    today_pnl = round(day.get("returned", 0.0) - day.get("staked", 0.0), 2)
    bankroll = {"balance": bank.get("balance"), "start": bank.get("start"),
                "high_water": bank.get("high_water"),
                "today_pnl": today_pnl, "limit": DAILY_LOSS_LIMIT,
                "room": round(DAILY_LOSS_LIMIT + today_pnl, 2),
                "breached": today_pnl <= -DAILY_LOSS_LIMIT}

    return {"tickets": tickets, "state": state, "log": log,
            "bankroll": bankroll,
            "thresholds": {"cash": CASHOUT_MULT, "arm": TRAIL_ARM_MULT,
                           "trail": TRAIL_PCT}}


PAGE = r"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Parlay Engine</title>
<style>
:root{
  color-scheme: light;
  --page:#f9f9f7; --surface:#fcfcfb; --ink:#0b0b0b; --ink2:#52514e;
  --muted:#898781; --grid:#e1e0d9; --axis:#c3c2b7;
  --border:rgba(11,11,11,.10);
  --pos:#2a78d6; --neg:#e34948; --good-text:#006300;
  --status-good:#0ca30c; --status-warn:#fab219; --status-crit:#d03b3b;
}
@media (prefers-color-scheme: dark){
  :root:not([data-theme="light"]){
    color-scheme: dark;
    --page:#0d0d0d; --surface:#1a1a19; --ink:#ffffff; --ink2:#c3c2b7;
    --muted:#898781; --grid:#2c2c2a; --axis:#383835;
    --border:rgba(255,255,255,.10);
    --pos:#3987e5; --neg:#e66767; --good-text:#0ca30c;
  }
}
:root[data-theme="dark"]{
  color-scheme: dark;
  --page:#0d0d0d; --surface:#1a1a19; --ink:#ffffff; --ink2:#c3c2b7;
  --muted:#898781; --grid:#2c2c2a; --axis:#383835;
  --border:rgba(255,255,255,.10);
  --pos:#3987e5; --neg:#e66767; --good-text:#0ca30c;
}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);
  font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;padding:20px}
h1{font-size:18px;margin:0}
h2{font-size:13px;font-weight:600;color:var(--ink2);margin:26px 0 10px;
  text-transform:uppercase;letter-spacing:.04em}
header{display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap}
.sub{color:var(--muted);font-size:12px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-top:14px}
.tile{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:12px 14px}
.tile .k{font-size:12px;color:var(--ink2)}
.tile .v{font-size:26px;font-weight:650;margin-top:2px}
.tile .d{font-size:12px;color:var(--muted);margin-top:2px}
.pnl-pos{color:var(--good-text)} .pnl-neg{color:var(--status-crit)}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:10px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:12px 14px}
.card .top{display:flex;justify-content:space-between;gap:8px;align-items:baseline}
.fam{font-size:11px;font-weight:600;color:var(--ink2);border:1px solid var(--border);
  border-radius:999px;padding:1px 8px}
.name{font-weight:650}
.mult{color:var(--ink2);font-size:12px}
.meter{position:relative;height:10px;background:var(--grid);border-radius:5px;margin:10px 0 4px}
.meter .fill{position:absolute;left:0;top:0;bottom:0;background:var(--pos);
  border-radius:5px 4px 4px 5px;min-width:2px}
.meter .peak{position:absolute;top:-2px;bottom:-2px;width:2px;background:var(--ink2)}
.meter .mark{position:absolute;top:-2px;bottom:-2px;width:1px;background:var(--axis)}
.mlbl{display:flex;justify-content:space-between;font-size:11px;color:var(--muted)}
.legs{margin:8px 0 0;padding:0;list-style:none;font-size:13px}
.legs li{display:flex;gap:6px;padding:2px 0;color:var(--ink2)}
.legs .st{width:16px;text-align:center}
.legs .odds{margin-left:auto;color:var(--muted);font-variant-numeric:tabular-nums;white-space:nowrap}
.src{font-size:10px;border:1px solid var(--border);border-radius:4px;padding:0 3px;
  color:var(--muted);vertical-align:1px}
.edge-pos{color:var(--good-text)} .edge-neg{color:var(--status-crit)}
.fam.sport{font-weight:700;letter-spacing:.03em}
.chart{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:14px}
.cut{font-size:11px;color:var(--muted);text-transform:uppercase;
  letter-spacing:.04em;margin:4px 0 2px}
.cut:not(:first-child){margin-top:14px;padding-top:12px;
  border-top:1px solid var(--grid)}
.row{display:grid;grid-template-columns:64px 1fr 74px;align-items:center;gap:10px;height:30px}
.row .lbl{font-size:12px;color:var(--ink2);text-align:right}
.row .val{font-size:12px;font-variant-numeric:tabular-nums}
.track{position:relative;height:100%}
.track .zero{position:absolute;left:50%;top:0;bottom:0;width:1px;background:var(--axis)}
.bar{position:absolute;top:8px;height:14px;border-radius:4px}
.bar:hover{filter:brightness(1.12)}
table{width:100%;border-collapse:collapse;background:var(--surface);
  border:1px solid var(--border);border-radius:10px;overflow:hidden;font-size:13px}
th{font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);
  text-align:left;padding:8px 10px;border-bottom:1px solid var(--grid)}
td{padding:6px 10px;border-bottom:1px solid var(--grid);color:var(--ink2);
  font-variant-numeric:tabular-nums}
tr:last-child td{border-bottom:0}
.empty{color:var(--muted);padding:14px;background:var(--surface);
  border:1px dashed var(--border);border-radius:10px}
#tip{position:fixed;pointer-events:none;background:var(--ink);color:var(--page);
  font-size:12px;padding:4px 8px;border-radius:6px;display:none;z-index:9}
.wrap{overflow-x:auto}
</style></head>
<body>
<header>
  <h1>🎟 Parlay Engine</h1>
  <span class="sub" id="updated">loading…</span>
</header>
<div class="tiles" id="tiles"></div>
<h2>Open tickets</h2>
<div class="cards" id="open"></div>
<h2>Settled P/L</h2>
<div class="chart" id="chart"></div>
<h2>Finished tickets</h2>
<div class="wrap" id="done"></div>
<h2>Recent events</h2>
<div class="wrap" id="log"></div>
<div id="tip"></div>
<script>
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g,
  c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const usd = v => (v < 0 ? "-$" : "$") + Math.abs(v).toFixed(2);
const DONE = ["DEAD","WON_FULL","CASHED","KILLED"];
const RET = t => t.status === "CASHED" ? (t.cashed ?? t.value) : t.value;

function tiles(ts, bank){
  const open = ts.filter(t => t.status === "OPEN");
  const done = ts.filter(t => DONE.includes(t.status));
  const staked = done.reduce((a,t) => a + t.stake, 0);
  const ret = done.reduce((a,t) => a + RET(t), 0);
  const pnl = ret - staked;
  const hits = done.filter(t => t.status === "WON_FULL").length;
  const pulls = done.filter(t => t.status === "CASHED").length;
  const cls = v => v > 0 ? "pnl-pos" : v < 0 ? "pnl-neg" : "";
  const arrow = v => v > 0 ? "▲ " : v < 0 ? "▼ " : "";

  let bankTile = "";
  if(bank && bank.balance !== null && bank.balance !== undefined){
    const warn = bank.breached ? "🛑 limit hit — no new tickets"
                              : `${usd(bank.room)} room to limit`;
    bankTile = `<div class="tile"><div class="k">Bankroll</div>
      <div class="v">${usd(bank.balance)}</div>
      <div class="d"><span class="${cls(bank.today_pnl)}">today
        ${arrow(bank.today_pnl)}${usd(bank.today_pnl)}</span> · ${warn}</div></div>`;
  }
  $("tiles").innerHTML = bankTile + `
    <div class="tile"><div class="k">Open tickets</div><div class="v">${open.length}</div>
      <div class="d">${usd(open.reduce((a,t)=>a+t.stake,0))} at risk</div></div>
    <div class="tile"><div class="k">Net P/L (settled)</div>
      <div class="v ${cls(pnl)}">${arrow(pnl)}${usd(pnl)}</div>
      <div class="d">${usd(staked)} staked → ${usd(ret)}</div></div>
    <div class="tile"><div class="k">Full hits</div><div class="v">${hits}</div>
      <div class="d">of ${done.length} finished</div></div>
    <div class="tile"><div class="k">Rug-pulls</div><div class="v">${pulls}</div>
      <div class="d">cash-outs taken</div></div>`;
}

function meter(t, th){
  const scale = t.stake * th.cash * 1.25;           // 4x sits at 80% of track
  const pct = v => Math.min(100, v / scale * 100);
  const armed = t.peak >= th.arm * t.stake;
  return `<div class="meter">
      <div class="fill" style="width:${pct(t.value)}%"></div>
      <div class="peak" style="left:${pct(t.peak)}%" title="peak ${usd(t.peak)}"></div>
      <div class="mark" style="left:${pct(th.arm*t.stake)}%"></div>
      <div class="mark" style="left:${pct(th.cash*t.stake)}%"></div>
    </div>
    <div class="mlbl"><span>value ${usd(t.value)} · peak ${usd(t.peak)}</span>
    <span>${armed ? "🟡 trail armed" : ""} cash @ ${usd(th.cash*t.stake)}</span></div>`;
}

const ICON = {WON:"✅", LOST:"❌", PENDING:"⏳"};
const SPORT = t => (t.sport ?? "mlb").toUpperCase();

function legLine(L){
  const edge = (L.edge === undefined || L.edge === null) ? "" :
    ` <span class="src ${L.edge >= 0 ? "edge-pos" : "edge-neg"}">${
      L.edge >= 0 ? "+" : ""}${(L.edge*100).toFixed(1)}%</span>`;
  return `<li><span class="st">${ICON[L.status] ?? "⏳"}</span>
      <span>${esc(L.pick)}</span>
      <span class="odds">${L.odds}
        <span class="src">${esc(L.odds_src ?? "model")}</span>${edge}</span></li>`;
}

function openCards(ts, th){
  const open = ts.filter(t => t.status === "OPEN");
  if(!open.length){ $("open").innerHTML = `<div class="empty">No open tickets.</div>`; return; }
  $("open").innerHTML = open.map(t => `
    <div class="card">
      <div class="top"><span><span class="fam sport">${SPORT(t)}</span>
        <span class="fam">${esc(t.family)}</span>
        <span class="name">${esc(t.name)}</span></span>
        <span class="mult">${t.combined}x → ${usd(t.potential)}</span></div>
      ${meter(t, th)}
      <ul class="legs">${t.legs.map(legLine).join("")}</ul>
    </div>`).join("");
}

function chart(ts){
  const done = ts.filter(t => DONE.includes(t.status));
  if(!done.length){ $("chart").innerHTML = `<div class="empty">No settled tickets yet.</div>`; return; }
  const sports = [...new Set(done.map(SPORT))];
  const cut = (label, keys, sel) => ({label, rows: keys.map(k => {
    const ft = done.filter(t => sel(t, k));
    return {k, n: ft.length, pnl: ft.reduce((a,t) => a + RET(t) - t.stake, 0)};
  }).filter(r => r.n)});

  // two views of the SAME money — labelled so the totals aren't read as additive
  const cuts = [cut("By family", ["MAIN","TOTALS","CRUNCH"],
                    (t,k) => t.family === k)];
  if(sports.length > 1)
    cuts.push(cut("By sport", sports, (t,k) => SPORT(t) === k));

  const all = cuts.flatMap(c => c.rows);
  const max = Math.max(...all.map(r => Math.abs(r.pnl)), 0.1);
  $("chart").innerHTML = cuts.filter(c => c.rows.length).map(c => `
    <div class="cut">${c.label}</div>` + c.rows.map(r => {
      const w = Math.abs(r.pnl) / max * 46;           // % of half-track
      const pos = r.pnl >= 0;
      return `<div class="row"><span class="lbl">${r.k}</span>
        <div class="track"><div class="zero"></div>
          <div class="bar" style="background:var(--${pos?"pos":"neg"});
            ${pos ? "left:50%" : "right:50%"};width:${Math.max(w,0.8)}%"
            data-tip="${r.k}: ${usd(r.pnl)} over ${r.n} tickets"></div></div>
        <span class="val ${r.pnl>0?"pnl-pos":r.pnl<0?"pnl-neg":""}">${usd(r.pnl)}</span>
      </div>`;}).join("")).join("");
}

function doneTable(ts){
  const done = ts.filter(t => DONE.includes(t.status)).slice().reverse();
  if(!done.length){ $("done").innerHTML = `<div class="empty">Nothing settled yet.</div>`; return; }
  $("done").innerHTML = `<table><tr><th>Sport</th><th>Family</th><th>Ticket</th>
    <th>Odds</th><th>Outcome</th><th>Return</th></tr>` + done.map(t => `
    <tr><td>${SPORT(t)}</td><td>${esc(t.family)}</td><td>${esc(t.name)}</td>
      <td>${t.combined}x</td>
      <td>${{"WON_FULL":"🚀 hit in full","CASHED":"💰 rug-pulled",
             "DEAD":"💀 dead","KILLED":"🔪 killed"}[t.status]}</td>
      <td>${usd(RET(t))} on ${usd(t.stake)}</td></tr>`).join("") + "</table>";
}

function logTable(rows){
  if(!rows.length){ $("log").innerHTML = `<div class="empty">No log events.</div>`; return; }
  $("log").innerHTML = `<table><tr><th>Time (UTC)</th><th>Event</th>
    <th>Detail</th><th>Value</th></tr>` + rows.map(r => `
    <tr><td>${esc((r.ts ?? "").slice(0,19).replace("T"," "))}</td>
      <td>${esc(r.event)}</td><td>${esc(r.detail)}</td><td>${esc(r.value)}</td></tr>`
    ).join("") + "</table>";
}

const tip = $("tip");
document.addEventListener("mousemove", e => {
  const el = e.target.closest("[data-tip]");
  if(el){ tip.textContent = el.dataset.tip; tip.style.display = "block";
    tip.style.left = (e.clientX + 12) + "px"; tip.style.top = (e.clientY - 28) + "px";
  } else tip.style.display = "none";
});

async function refresh(){
  try{
    const d = await (await fetch("/data")).json();
    tiles(d.tickets, d.bankroll); openCards(d.tickets, d.thresholds);
    chart(d.tickets); doneTable(d.tickets); logTable(d.log);
    $("updated").textContent = "updated " + new Date().toLocaleTimeString();
  }catch(e){ $("updated").textContent = "fetch failed — is the engine dir correct?"; }
}
refresh(); setInterval(refresh, 15000);
</script>
</body></html>
"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/data":
            body = json.dumps(read_data()).encode()
            ctype = "application/json"
        elif self.path in ("/", "/index.html"):
            body = PAGE.encode()
            ctype = "text/html; charset=utf-8"
        elif self.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Parlay dashboard on http://127.0.0.1:{port}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
