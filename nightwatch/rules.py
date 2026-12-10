"""Compiled-rule evaluation (Rule Language §1.3, §1.4)."""
import unicodedata

from .facts import MISSING

SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def _is_num(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _same_type(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool)
    if _is_num(a) or _is_num(b):
        return _is_num(a) and _is_num(b)
    if isinstance(a, float) or isinstance(b, float):
        return False
    return type(a) is type(b)


def _eq(a, b):
    return _same_type(a, b) and a == b


def _norm(s):
    return unicodedata.normalize("NFC", s).lower()


def eval_leaf(fact_val, op, value):
    if op == "is_missing":
        return fact_val is MISSING or fact_val is None
    if fact_val is MISSING or fact_val is None:
        return False
    if isinstance(fact_val, (dict, list)):
        return False
    if op == "eq":
        return _eq(fact_val, value)
    if op == "neq":
        if not _same_type(fact_val, value):
            return False
        return fact_val != value
    if op in ("gt", "gte", "lt", "lte"):
        if not _is_num(fact_val) or not _is_num(value):
            return False
        if op == "gt":
            return fact_val > value
        if op == "gte":
            return fact_val >= value
        if op == "lt":
            return fact_val < value
        return fact_val <= value
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        hit = any(_eq(fact_val, x) for x in value)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(fact_val, str) or not isinstance(value, list):
            return False
        f = _norm(fact_val)
        for x in value:
            if isinstance(x, str) and _norm(x) in f:
                return True
        return False
    return False


def eval_cond(cond, facts):
    if not isinstance(cond, dict):
        return False
    if "all" in cond:
        return all(eval_cond(c, facts) for c in (cond["all"] or []))
    if "any" in cond:
        return any(eval_cond(c, facts) for c in (cond["any"] or []))
    if "not" in cond:
        return not eval_cond(cond["not"], facts)
    if "fact" in cond:
        return eval_leaf(facts.get(cond["fact"]), cond.get("op"), cond.get("value"))
    return False


def cond_facts(cond, out):
    """Collect fact names (non event.*) read by a condition."""
    if not isinstance(cond, dict):
        return
    for k in ("all", "any"):
        if k in cond:
            for c in cond[k] or []:
                cond_facts(c, out)
            return
    if "not" in cond:
        cond_facts(cond["not"], out)
        return
    f = cond.get("fact")
    if isinstance(f, str) and not f.startswith("event.") and f not in out:
        out.append(f)


def run_rules(compiled, facts):
    """compiled: dict(default=..., rules=[compiled rule sorted]).
    Returns decision, reason_codes, matched_rules, freeze."""
    matched = []
    decisions = []
    for r in compiled["rules"]:
        if eval_cond(r["when"], facts):
            matched.append(r)
            if r.get("stop"):
                break
    if not matched:
        d = compiled["default"]
        return d.get("decision", "APPROVE"), [d.get("reason", "NONE")], [], False
    final = max((r["then"]["decision"] for r in matched), key=lambda d: SEVERITY.get(d, 0))
    reasons = []
    for r in matched:
        rc = r["then"].get("reason", "NONE")
        if rc != "NONE" and rc not in reasons:
            reasons.append(rc)
    if not reasons:
        reasons = ["NONE"]
    freeze = final == "DECLINE" and any(
        r["then"]["decision"] == "DECLINE" and r["then"].get("freeze") for r in matched)
    return final, reasons, [r["id"] for r in matched], freeze
