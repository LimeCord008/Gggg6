"""Telegram notifications and command polling (/tickets /parlay_report /kill)."""

import os

import requests

from .config import STATE_FILE
from .execution import ADAPTER
from .utils import save_json


def tg_send(msg):
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not tok or not chat:
        return
    try:
        requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                      json={"chat_id": chat, "text": msg}, timeout=10)
    except Exception:
        pass


def parlay_report(tickets):
    done = [t for t in tickets if t["status"] in
            ("DEAD", "WON_FULL", "CASHED", "KILLED")]
    if not done:
        return "No finished tickets yet."
    lines = [f"🎟 PARLAY REPORT ({ADAPTER.name})"]
    for fam in ("MAIN", "TOTALS", "CRUNCH"):
        ft = [t for t in done if t.get("family") == fam]
        if not ft:
            continue
        staked = sum(t["stake"] for t in ft)
        ret = sum(t.get("cashed", t["value"]) for t in ft)
        hits = sum(1 for t in ft if t["status"] == "WON_FULL")
        cashes = sum(1 for t in ft if t["status"] == "CASHED")
        lines.append(f"{fam}: {len(ft)} tickets | hits {hits} | "
                     f"rug-pulls {cashes} | ${staked:.2f} → ${ret:.2f} "
                     f"({ret-staked:+.2f})")
    return "\n".join(lines)


def tg_poll(tickets, state, kill_fn):
    tok = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not tok:
        return
    try:
        r = requests.get(f"https://api.telegram.org/bot{tok}/getUpdates",
                         params={"offset": state.get("tg_offset", 0) + 1,
                                 "timeout": 0}, timeout=10).json()
        for u in r.get("result", []):
            state["tg_offset"] = u["update_id"]
            text = (u.get("message", {}) or {}).get("text", "").strip().lower()
            if text == "/kill":
                kill_fn("telegram /kill")
            elif text == "/tickets":
                open_t = [t for t in tickets if t["status"] == "OPEN"]
                if not open_t:
                    tg_send("No open tickets.")
                for t in open_t:
                    legs = "\n".join(
                        f'  {"✅" if L["status"]=="WON" else "⏳"} {L["pick"]}'
                        for L in t["legs"])
                    tg_send(f'🎟 [{t["family"]}] "{t["name"]}" {t["combined"]}x | '
                            f'value ${t["value"]:.2f} (peak ${t["peak"]:.2f})\n{legs}')
            elif text == "/parlay_report":
                tg_send(parlay_report(tickets))
        save_json(STATE_FILE, state)
    except Exception:
        pass
