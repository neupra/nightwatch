"""Replay a Night Watch practice night against a running service and diff the answers.

usage: python3 tests/replay.py Night_Watch_Night_0.json [base_url]
"""
import json
import sys
import threading
import time
import urllib.request
import urllib.error


def post(base, ev):
    data = json.dumps(ev).encode()
    req = urllib.request.Request(base + "/decide", data=data, headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read()), time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), time.time() - t0


def compare(exp_status, exp, status, got):
    errs = []
    if status != exp_status:
        errs.append(f"status {status} != {exp_status}")
    for k, v in exp.items():
        if k == "explanation":
            continue
        if k == "facts":
            for fk, fv in v.items():
                if (got.get("facts") or {}).get(fk, None) != fv:
                    errs.append(f"facts[{fk}] {(got.get('facts') or {}).get(fk)!r} != {fv!r}")
            continue
        if got.get(k) != v:
            errs.append(f"{k}: {got.get(k)!r} != {v!r}")
    return errs


def main():
    night = json.load(open(sys.argv[1]))
    base = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"
    dels = night["deliveries"]
    i = 0
    bad = 0
    results = {}
    while i < len(dels):
        d = dels[i]
        if d.get("wave") == "ooo":
            block = [d]
            j = i + 1
            while j < len(dels) and dels[j].get("wave") == "ooo" and dels[j].get("block") == d.get("block"):
                block.append(dels[j])
                j += 1
            order = None
            for w in night.get("waves", []):
                if w.get("kind") == "ooo" and sorted(w["order"]) == sorted(x["event"]["seq"] for x in block):
                    order = w["order"]
            by_seq = {x["event"]["seq"]: x for x in block}
            send = [by_seq[s] for s in order] if order else block
            threads = []
            for k, x in enumerate(send):
                def run(x=x):
                    results[id(x)] = post(base, x["event"])
                th = threading.Thread(target=run)
                th.start()
                threads.append(th)
                time.sleep(0.05)
            for th in threads:
                th.join()
            for x in block:
                st, body, dt = results[id(x)]
                errs = compare(x["status"], x["body"], st, body)
                print(("OK " if not errs else "BAD"), x["event"]["seq"], x["event"]["type"], f"{dt*1000:.0f}ms", errs)
                bad += bool(errs)
            i = j
        else:
            st, body, dt = post(base, d["event"])
            errs = compare(d["status"], d["body"], st, body)
            print(("OK " if not errs else "BAD"), d["event"]["seq"], d["event"]["type"], f"{dt*1000:.0f}ms", errs)
            if errs:
                print("   got:", json.dumps(body)[:400])
            bad += bool(errs)
            i += 1
    print("FAILED" if bad else "ALL PASS", bad)


if __name__ == "__main__":
    main()
