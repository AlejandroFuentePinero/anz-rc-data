"""PROTOTYPE (issue 18), throwaway: the Belt's lineage from the built site data, for site/belt-prototype.html.

Run: python3 scripts/belt_prototype.py  (writes site/data/belt-prototype.json)
"""
import glob
import json
from pathlib import Path

ORDER = [f"Round {i}" for i in range(1, 10)] + ["Quarterfinal", "Semifinal", "Final"]
players = {}
for f in glob.glob("site/data/players/*.json"):
    d = json.loads(Path(f).read_text())
    players[d["slug"]] = d
rcs = json.loads(Path("site/data/rcs.json").read_text())
by = {s: {(m["cycle"], m["round"]): m for m in p["matches"]} for s, p in players.items()}
rounds = sorted({k for p in by.values() for k in p}, key=lambda k: (k[0], ORDER.index(k[1])))
name = lambda s: players[s]["name"]

first = next(s for s, p in by.items() if p.get((1, "Final"), {}).get("result") == "Win")
fm = by[first][(1, "Final")]
reigns = [{"holder": first, "from": fm["opponent"]["slug"], "cycle": 1, "round": "Final",
           "games": fm["games"], "reconstructed": fm["reconstructed"], "matches": []}]
log = []  # every Match the holder played as holder
holder = first
entered = {s: {rc["cycle"] for rc in p["rcs"]} for s, p in players.items()}
for k in rounds:
    if k[0] == 1:
        continue
    m = by[holder].get(k)
    if not m:
        continue
    opp = m["opponent"]["slug"] if m.get("opponent") else None
    entry = {"cycle": k[0], "round": k[1], "holder": holder, "opponent": opp, "result": m["result"],
             "games": m["games"], "reconstructed": m["reconstructed"]}
    log.append(entry)
    reigns[-1]["matches"].append(entry)
    if m["result"] == "Loss":
        holder = opp
        reigns.append({"holder": holder, "from": entry["holder"], "cycle": k[0], "round": k[1],
                       "games": "-".join(reversed(m["games"].split("-")[:2])) + "-" + m["games"].split("-")[2] if m["games"] else None,
                       "reconstructed": m["reconstructed"], "matches": []})

for r in reigns:
    w = sum(m["result"] == "Win" for m in r["matches"])
    l = sum(m["result"] == "Loss" for m in r["matches"])
    d = sum(m["result"] in ("Draw", "Intentional Draw") for m in r["matches"])
    r["record"] = f"{w}-{l}-{d}"
    r["wins"] = w
    last = r["matches"][-1] if r["matches"] else None
    r["until"] = {"cycle": last["cycle"], "round": last["round"]} if last and last["result"] == "Loss" else None
    r["idle"] = [c for c in range(r["cycle"] + 1, (r["until"] or {"cycle": rcs[-1]["cycle"] + 1})["cycle"] + (0 if r["until"] else 0))
                 if c not in entered[r["holder"]]]

names = {s: name(s) for s in {r["holder"] for r in reigns} | {r["from"] for r in reigns} | {m["opponent"] for m in log if m["opponent"]}}
out = {"rcs": [{"cycle": rc["cycle"], "format": rc["format"], "city": rc["city"], "date": rc["date"],
                "winner": rc["winner"]["slug"]} for rc in rcs],
       "names": names, "reigns": reigns, "log": log}
Path("site/data/belt-prototype.json").write_text(json.dumps(out, indent=1))
print(len(reigns) - 1, "changes;", len({r["holder"] for r in reigns}), "holders; now", name(holder))
for r in reigns:
    print(r["cycle"], r["round"], name(r["holder"]), "from", name(r["from"]), r["record"], "idle", r["idle"])
