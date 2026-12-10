"""Synthetic edge-case night: ordering, duplicates, validation, holds, verdicts, freeze, INTERNAL."""
import json, sys, threading, time, urllib.request, urllib.error
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
SID = "T-%d" % int(time.time() * 1000)

def post(ev, raw=None):
    data = raw if raw is not None else json.dumps(ev).encode()
    req = urllib.request.Request(BASE + "/decide", data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())

CUST = {"id": "C-1", "segment": "ELDERLY", "age_band": "60+", "account_age_days": 3000, "last_active_days": 400,
        "avg_monthly_out": 10000, "home_geo": "Rajshahi"}
CUST2 = dict(CUST, id="C-2", segment="STUDENT", age_band="18-25")
def ts(m): return "2026-12-10T22:%02d:00+06:00" % m
def ev(seq, typ, m, **kw):
    e = {"session_id": SID, "seq": seq, "type": typ, "ts": ts(m), "received_at": ts(m)}
    e.update(kw); return e
def tr(seq, m, amt, cp="X-9", rail="NPSB", acc="A-1", cust=CUST, first_seen=None, memo=None):
    return ev(seq, "TRANSFER", m, customer=cust, account_id=acc, amount=amt, rail=rail, device_id="D-1", geo="Dhaka",
              counterparty={"account_id": cp, "bank": "B", "name": "N", "first_seen": first_seen}, memo=memo)

rules = {"version": "T", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
  {"id": "R1", "priority": 1, "enabled": True, "text": "If the amount is 30000 or more, hold it for the analysts as an account takeover and keep checking the rest."},
  {"id": "R2", "priority": 2, "enabled": True, "text": "If the payee has been confirmed by the analysts as a fraudster, decline it as mule activity, freeze the account, and don't check any further rules."},
  {"id": "R0", "priority": 2, "enabled": False, "text": "If the amount is 1 or more, decline it as card testing and keep checking the rest."},
]}
cfg = {"night_start": ts(0), "night_end": "2026-12-11T04:00:00+06:00", "hold_capacity_per_hour": 2, "gap_timeout_ms": 1500,
       "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000}, {"account_id": "A-2", "customer_id": "C-2", "balance": 5000}], "rules": rules}
checks = []
def chk(name, got, exp):
    ok = all(got[1].get(k) == v for k, v in exp.items() if k != "status") and got[0] == exp.get("status", 200)
    print("OK " if ok else "BAD", name, got if not ok else "")
    checks.append(ok)

chk("unknown session", post(ev(2, "LOGIN", 1, customer=CUST, device_id="D", geo="G", success=True)), {"status": 400, "error": "UNKNOWN_SESSION"})
chk("start", post(ev(1, "SESSION_START", 0, config=cfg)), {"decision": "ACK"})
chk("dup start", post(ev(1, "SESSION_START", 0, config=cfg)), {"decision": "ACK"})
chk("malformed", post(None, raw=b"{bad"), {"status": 400, "error": "MALFORMED_JSON"})
chk("bad amount", post(tr(2, 1, -5)), {"status": 400, "error": "INVALID_FIELD"})
chk("bad rail", post(tr(2, 1, 5, rail="SWIFT")), {"status": 400, "error": "INVALID_FIELD"})
e = tr(2, 1, 5); del e["counterparty"]["first_seen"]
chk("missing first_seen key", post(e), {"status": 400, "error": "MISSING_FIELD"})
chk("unknown type", post(ev(2, "FOO", 1)), {"status": 400, "error": "UNKNOWN_TYPE"})
chk("unknown account", post(tr(2, 1, 5, acc="A-9")), {"status": 400, "error": "UNKNOWN_ACCOUNT"})
chk("internal unknown cp", post(tr(2, 1, 5, rail="INTERNAL", cp="A-77")), {"status": 400, "error": "UNKNOWN_ACCOUNT"})
chk("bad ts", post(dict(tr(2, 1, 5), ts="2026-12-10 22:01:00")), {"status": 400, "error": "INVALID_FIELD"})
chk("hold 1", post(tr(2, 1, 30000)), {"decision": "HOLD", "balance_after": 70000, "matched_rules": ["R1"]})
chk("dup", post(tr(2, 1, 30000)), {"decision": "HOLD", "balance_after": 70000})
chk("mismatch", post(tr(2, 1, 30001)), {"status": 409, "error": "PAYLOAD_MISMATCH"})
chk("hold 2", post(tr(3, 2, 30000, cp="X-8")), {"decision": "HOLD", "balance_after": 40000})
chk("cap exceeded", post(tr(4, 3, 30000, cp="X-7")), {"decision": "APPROVE", "reason_codes": ["HOLD_CAPACITY_EXCEEDED"], "matched_rules": ["R1"], "balance_after": 10000})
chk("verdict fraud", post(ev(5, "ANALYST_VERDICT", 4, ref_seq=2, verdict="FRAUD")), {"decision": "ACK"})
chk("funds after release", post(tr(6, 5, 1000, cp="X-1")), {"decision": "APPROVE", "balance_after": 39000})
chk("verdict legit", post(ev(7, "ANALYST_VERDICT", 6, ref_seq=3, verdict="LEGIT")), {"decision": "ACK"})
chk("confirmed fraud payee -> freeze", post(tr(8, 7, 100, cp="X-9")), {"decision": "DECLINE", "reason_codes": ["MULE_ACTIVITY"], "actions": [{"type": "FREEZE", "account_id": "A-1"}], "balance_after": 39000})
chk("frozen", post(tr(9, 8, 100, cp="X-1")), {"decision": "DECLINE", "reason_codes": ["ACCOUNT_FROZEN"], "matched_rules": []})
chk("credit frozen", post(ev(10, "SALARY_CREDIT", 9, customer=CUST, account_id="A-1", amount=500, source="ACME")), {"decision": "APPROVE", "balance_after": 39500})
chk("insufficient", post(tr(11, 10, 6000, acc="A-2", cust=CUST2, cp="X-1")), {"decision": "DECLINE", "reason_codes": ["INSUFFICIENT_FUNDS"], "balance_after": 5000})
chk("internal approve", post(tr(12, 11, 1000, acc="A-2", cust=CUST2, cp="A-1", rail="INTERNAL")), {"decision": "APPROVE", "balance_after": 4000})
# gap: send 14 first, 13 never arrives -> 14 processed after ~1.5 s, then 13 late -> STALE
t0 = time.time()
chk("gap skip", post(ev(14, "SIM_SWAP", 13, customer=CUST)), {"decision": "ACK"})
print("   gap wait %.2fs" % (time.time() - t0))
chk("late stale", post(ev(13, "SIM_SWAP", 12, customer=CUST)), {"status": 409, "error": "STALE_SEQ"})
# out of order burst 17,16,15
res = {}
def go(s, m): res[s] = post(ev(s, "LOGIN", m, customer=CUST, device_id="D", geo="G", success=False))
ths = [threading.Thread(target=go, args=(s, s)) for s in (17, 16, 15)]
for th in ths: th.start(); time.sleep(0.03)
for th in ths: th.join()
for s in (15, 16, 17): chk(f"ooo {s}", res[s], {"decision": "ACK"})
chk("end", post(ev(18, "SESSION_END", 30)), {"decision": "ACK"})
print("PASS" if all(checks) else "SOME FAILED", sum(checks), "/", len(checks))
