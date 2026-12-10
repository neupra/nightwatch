"""Per-night state, in-order delivery and the decision pipeline (Problem Statement §6, §10)."""
import json
import threading
import time
from datetime import datetime

from .facts import (DHAKA, MISSING, MONEY_IN, MONEY_OUT, FactContext, parse_ts, tkey)
from .rules import cond_facts, run_rules
from .validate import Invalid, validate_body, validate_envelope
from . import compiler

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def _canon(ev):
    d = {k: v for k, v in ev.items() if k != "received_at"}
    return json.dumps(d, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class Session:
    def __init__(self, sid):
        self.sid = sid
        self.cond = threading.Condition()
        self.next_seq = 1
        self.results = {}        # seq -> (status, body, canon)
        self.pending = {}        # seq -> canon (in flight, waiting for its turn)
        self.given_up = set()
        self.gap_for = None      # next_seq value the gap timer is running for
        self.gap_deadline = None
        self.gap_ms = 1500
        self.accounts = {}       # account_id -> available balance
        self.customer_of = {}
        self.frozen = set()
        self.holds = {}          # seq -> dict(account, amount, open, internal_to)
        self.hold_used = {}      # 'YYYY-MM-DDTHH' -> count
        self.hold_cap = 0
        self.confirmed_fraud = set()
        self.history = []        # (event, epoch)
        self.events = {}         # seq -> event (processed, valid)
        self.ruleset = None      # compiled
        self.last_touch = time.time()


class Engine:
    def __init__(self):
        self.lock = threading.Lock()
        self.sessions = {}

    # ------------------------------------------------------------ entry point
    def handle(self, raw):
        """Return (status, body_dict)."""
        try:
            ev = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            return 400, {"error": "MALFORMED_JSON"}
        if not isinstance(ev, dict):
            return 400, {"error": "MALFORMED_JSON"}
        try:
            validate_envelope(ev)
        except Invalid as e:
            return e.status, {"error": e.code}

        sid = ev["session_id"]
        seq = ev["seq"]
        canon = _canon(ev)

        with self.lock:
            sess = self.sessions.get(sid)
            if sess is None:
                if ev["type"] != "SESSION_START":
                    return 400, {"error": "UNKNOWN_SESSION"}
                sess = Session(sid)
                self.sessions[sid] = sess
                new_session = True
            else:
                new_session = False

        with sess.cond:
            sess.last_touch = time.time()
            # duplicates / stale
            if seq in sess.results:
                st, body, c = sess.results[seq]
                if c != canon:
                    return 409, {"error": "PAYLOAD_MISMATCH"}
                return st, body
            if seq in sess.pending:
                if sess.pending[seq] != canon:
                    return 409, {"error": "PAYLOAD_MISMATCH"}
                while seq not in sess.results:
                    sess.cond.wait(0.05)
                st, body, c = sess.results[seq]
                return st, body
            if seq < sess.next_seq or seq in sess.given_up:
                return 409, {"error": "STALE_SEQ"}

            # validate body (no state change if invalid)
            try:
                if ev["type"] == "SESSION_START" and seq != 1:
                    raise Invalid(400, "INVALID_FIELD")
                validate_body(ev, sess if ev["type"] != "SESSION_START" else None)
            except Invalid as e:
                if new_session and not sess.results:
                    with self.lock:
                        self.sessions.pop(sid, None)
                return e.status, {"error": e.code}

            sess.pending[seq] = canon
            try:
                while True:
                    if seq == sess.next_seq:
                        status, body = self._process(sess, ev)
                        sess.results[seq] = (status, body, canon)
                        sess.next_seq = seq + 1
                        sess.gap_for = None
                        sess.cond.notify_all()
                        return status, body
                    # someone earlier is missing or in flight
                    now = time.monotonic()
                    if sess.next_seq not in sess.pending:
                        if sess.gap_for != sess.next_seq:
                            sess.gap_for = sess.next_seq
                            sess.gap_deadline = now + sess.gap_ms / 1000.0
                        if now >= sess.gap_deadline:
                            lowest = min(s for s in sess.pending if s >= sess.next_seq)
                            for s in range(sess.next_seq, lowest):
                                sess.given_up.add(s)
                            sess.next_seq = lowest
                            sess.gap_for = None
                            sess.cond.notify_all()
                            continue
                        sess.cond.wait(max(0.005, sess.gap_deadline - now))
                    else:
                        sess.cond.wait(0.05)
            finally:
                sess.pending.pop(seq, None)
                sess.cond.notify_all()

    # ------------------------------------------------------------ pipeline
    def _process(self, sess, ev):
        t = ev["type"]
        ts = parse_ts(ev["ts"]).timestamp()
        if t == "SESSION_START":
            c = ev["config"]
            sess.gap_ms = c["gap_timeout_ms"]
            sess.hold_cap = c["hold_capacity_per_hour"]
            for a in c["accounts"]:
                sess.accounts[a["account_id"]] = a["balance"]
                sess.customer_of[a["account_id"]] = a["customer_id"]
            compiled = compiler.compile_ruleset(c["rules"])
            self._store(sess, ev, ts)
            if compiled is None:
                sess.ruleset = {"default": c["rules"]["default"], "rules": [], "fact_names": []}
                return 422, {"error": "COMPILATION_FAILED"}
            sess.ruleset = compiled
            return 200, dict(ACK)
        if t == "RULES_UPDATE":
            compiled = compiler.compile_ruleset(ev["rules"])
            self._store(sess, ev, ts)
            if compiled is None:
                return 422, {"error": "COMPILATION_FAILED"}
            sess.ruleset = compiled
            return 200, dict(ACK)
        if t == "ANALYST_VERDICT":
            self._verdict(sess, ev)
            self._store(sess, ev, ts)
            return 200, dict(ACK)
        if t in MONEY_IN:
            acc = ev["account_id"]
            sess.accounts[acc] += ev["amount"]
            self._store(sess, ev, ts)
            return 200, {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [], "actions": [],
                         "balance_after": sess.accounts[acc],
                         "explanation": f"Money in: credited {ev['amount']} Taka to {acc}; no rules run."}
        if t in MONEY_OUT:
            body = self._money_out(sess, ev, ts)
            self._store(sess, ev, ts)
            return 200, body
        self._store(sess, ev, ts)
        return 200, dict(ACK)

    def _store(self, sess, ev, ts):
        sess.history.append((ev, ts))
        sess.events[ev["seq"]] = ev

    def _verdict(self, sess, ev):
        ref = ev["ref_seq"]
        if ref >= ev["seq"]:
            return
        target = sess.events.get(ref)
        if target is None:
            return
        if ev["verdict"] == "FRAUD" and target.get("type") == "TRANSFER":
            sess.confirmed_fraud.add(tkey(target["counterparty"].get("account_id")))
        h = sess.holds.get(ref)
        if h is None or not h["open"]:
            return
        h["open"] = False
        if ev["verdict"] == "FRAUD":
            sess.accounts[h["account"]] += h["amount"]
        else:
            if h["internal_to"] is not None and h["internal_to"] in sess.accounts:
                sess.accounts[h["internal_to"]] += h["amount"]

    def _money_out(self, sess, ev, ts):
        acc = ev["account_id"]
        amt = ev["amount"]
        bal = sess.accounts[acc]
        if acc in sess.frozen:
            return {"decision": "DECLINE", "reason_codes": ["ACCOUNT_FROZEN"], "matched_rules": [], "actions": [],
                    "balance_after": bal, "explanation": f"DECLINE: account {acc} is frozen."}
        if bal < amt:
            return {"decision": "DECLINE", "reason_codes": ["INSUFFICIENT_FUNDS"], "matched_rules": [],
                    "actions": [], "balance_after": bal,
                    "explanation": f"DECLINE: available balance {bal} is lower than amount {amt}."}
        fc = FactContext(ev, ts, sess.history, bal, sess.confirmed_fraud)
        rs = sess.ruleset
        if rs is None:
            decision, reasons, matched, freeze = "APPROVE", ["NONE"], [], False
            fact_names = []
        else:
            decision, reasons, matched, freeze = run_rules(rs, fc)
            fact_names = rs["fact_names"]
        facts = {}
        for n in fact_names:
            v = fc.get(n)
            facts[n] = None if v is MISSING else v

        ruled_decision = decision
        if decision == "HOLD":
            hour = datetime.fromtimestamp(ts, DHAKA).strftime("%Y-%m-%dT%H")
            used = sess.hold_used.get(hour, 0)
            if used >= sess.hold_cap:
                decision = "APPROVE"
                reasons = ["HOLD_CAPACITY_EXCEEDED"]
            else:
                sess.hold_used[hour] = used + 1
        actions = []
        if decision == "DECLINE" and freeze:
            actions = [{"type": "FREEZE", "account_id": acc}]
            sess.frozen.add(acc)
        internal_to = None
        if ev["type"] == "TRANSFER" and ev.get("rail") == "INTERNAL":
            internal_to = ev["counterparty"]["account_id"]
        if decision == "APPROVE":
            sess.accounts[acc] -= amt
            if internal_to is not None and internal_to in sess.accounts:
                sess.accounts[internal_to] += amt
        elif decision == "HOLD":
            sess.accounts[acc] -= amt
            sess.holds[ev["seq"]] = dict(account=acc, amount=amt, open=True, internal_to=internal_to)

        fact_txt = ", ".join(f"{k}={json.dumps(v)}" for k, v in facts.items())
        if matched:
            expl = f"{decision} by {', '.join(matched)} ({', '.join(reasons)})"
            if ruled_decision != decision:
                expl += f"; rules said {ruled_decision} but this hour's analyst capacity is used up"
        else:
            expl = f"{decision}: no rule matched, ruleset default ({', '.join(reasons)})"
        if fact_txt:
            expl += f"; facts: {fact_txt}"
        expl += "."
        if actions:
            expl += f" Account {acc} frozen."
        return {"decision": decision, "reason_codes": reasons, "matched_rules": matched, "actions": actions,
                "balance_after": sess.accounts[acc], "facts": facts, "explanation": expl}
