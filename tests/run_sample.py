"""Runs the engine on the sample CSVs in data/ and checks every rule.
Usage: python tests/run_sample.py path/to/data"""
import json, sys, os, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "docs", "engine"))
import api
from attendance import pattern_ok

data = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "data")
read = lambda f: open(os.path.join(data, f), encoding="utf-8").read()
state = {"settings": json.loads(api.default_settings())["settings"], "recruiters": [], "rounds": []}
def parse(kind, text, extra=None):
    r = json.loads(api.parse_file(kind, text, json.dumps(state), json.dumps(extra)))
    assert r["ok"], r
    if r["errors"]: print(kind, "ERRORS", r["errors"])
    if r["warnings"]: print(kind, "warnings", r["warnings"])
    return r["data"]
state["recruiters"] = parse("recruiters", read("recruiters.csv"))
state["preferences"] = parse("preferences", read("preferences.csv"))
state["separations"] = parse("separations", read("separations.csv"))
for name, g, counts, days, f in [("Philanthropy", 2, [14,13,12,11,10,9], [1,1,1,2,2,2], "avail_phil.csv"),
                                 ("Sisterhood", 3, [10,9,9,8,7], [1,1,1,2,2], "avail_sis.csv")]:
    state["rounds"].append({"name": name, "group_size": g, "floaters": 1, "pnm_counts": counts,
                            "party_days": days,
                            "availability": parse("availability", read(f), {"num_parties": len(counts)}),
                            "status": "draft"})
S = state["settings"]

# Day rules: overnight is a full break, and "in a row" resets each day.
days = [1, 1, 1, 2, 2, 2]
assert pattern_ok({2, 4}, 3, 0, days)          # last of day 1, 2nd of day 2: fine
assert not pattern_ok({2, 4}, 3, 0)            # same thing in a one-day round: break too short
assert not pattern_ok({0, 2}, 3, 0, days)      # 1-party break within day 1: too short
assert pattern_ok({0, 1, 2, 3, 4}, 3, 3, days) # 3 in a row, then 2 more the next day
assert not pattern_ok({0, 1, 2, 3}, 3, 3)      # 4 in a row in a one-day round
from attendance import max_feasible
assert max_feasible([1]*6, 3, 3, days) == 6 and max_feasible([1]*6, 3, 3) == 3
print("day rules: ok")
problems = 0
for i, rnd in enumerate(state["rounds"]):
    t = time.time()
    r = json.loads(api.generate(json.dumps(state), i, 0)); assert r["ok"], r.get("error")
    rnd["result"] = r["result"]; rnd["status"] = "final"
    print(f"\n== {rnd['name']}  ({time.time()-t:.2f}s)")
    for w in r["result"]["warnings"]: print("  WARN", w)
    seps = {tuple(p) for p in state["separations"]}
    on = {}
    for p, party in enumerate(r["result"]["parties"]):
        for grp in party["groups"]:
            for a in grp:
                for b in grp:
                    if (a, b) in seps: print("  SEPARATION VIOLATED", a, b); problems += 1
        for u in [x for gr in party["groups"] for x in gr] + party["floaters"]:
            if not rnd["availability"].get(u, [1]*99)[p]: print("  UNAVAILABLE", u, p); problems += 1
            on.setdefault(u, set()).add(p)
        print(f"  party {p+1}: need {party['needed']}, grouped {sum(map(len, party['groups']))}, groups {[len(x) for x in party['groups']]}, floaters {party['floaters']}")
    for u, s in on.items():
        if not pattern_ok(s, S["min_break"], S["max_in_a_row"], rnd["party_days"]): print("  BREAK RULE", u, sorted(s)); problems += 1
    sm = r["summary"]
    for p in sm["parties"]: print("  ", p)
    for p in sorted(sm["people"], key=lambda x: x["year"]):
        print(f"   {p['name']:13} {p['year']:9} avail {p['available']} target {p['target']:4} worked {p['worked']} floated {p['floated']} {p['pattern']} season {p['season_total']} {p['flag']}")
xl = api.export_xlsx(json.dumps(state)); open(os.path.join(HERE, "out.xlsx"), "wb").write(xl)
print("\nproblems:", problems, " xlsx bytes:", len(xl))
