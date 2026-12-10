"""Request validation (Problem Statement §7, §8.4)."""
import re

from .facts import parse_ts

EVENT_FIELDS = {
    "ANALYST_VERDICT": ["ref_seq", "verdict"],
    "BENEFICIARY_ADD": ["customer", "beneficiary"],
    "BILL_PAY": ["customer", "account_id", "amount", "biller_category"],
    "CARD_TXN": ["customer", "account_id", "amount", "card_id", "merchant", "entry_mode"],
    "DEVICE_CHANGE": ["customer", "old_device_id", "new_device_id"],
    "LOGIN": ["customer", "device_id", "geo", "success"],
    "MFS_CASHOUT": ["customer", "account_id", "amount", "agent_id", "geo"],
    "PASSWORD_RESET": ["customer", "device_id", "method"],
    "REMITTANCE_IN": ["customer", "account_id", "amount", "source_country"],
    "RULES_UPDATE": ["rules"],
    "SALARY_CREDIT": ["customer", "account_id", "amount", "source"],
    "SESSION_END": [],
    "SESSION_START": ["config"],
    "SIM_SWAP": ["customer"],
    "TRANSFER": ["customer", "account_id", "amount", "rail", "device_id", "geo", "counterparty"],
}

STRING_FIELDS = {"account_id", "biller_category", "card_id", "old_device_id", "new_device_id",
                 "device_id", "geo", "method", "source_country", "source", "agent_id"}
RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}
SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
           "DORMANT_REACTIVATION", "NONE"}


class Invalid(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _str(v):
    return isinstance(v, str)


def missing(code="MISSING_FIELD"):
    return Invalid(400, code)


def bad():
    return Invalid(400, "INVALID_FIELD")


def _req(obj, key):
    if not isinstance(obj, dict) or key not in obj or obj[key] is None:
        raise missing()
    return obj[key]


def _check_block(obj, spec):
    """spec: {field: checker}; all required & non-null."""
    if not isinstance(obj, dict):
        raise bad()
    for k in spec:
        if k not in obj or obj[k] is None:
            raise missing()
    for k, chk in spec.items():
        if not chk(obj[k]):
            raise bad()


CUSTOMER_SPEC = {
    "id": _str,
    "segment": lambda v: v in SEGMENTS,
    "age_band": lambda v: v in AGE_BANDS,
    "account_age_days": lambda v: _int(v) and v >= 0,
    "last_active_days": lambda v: _int(v) and v >= 0,
    "avg_monthly_out": lambda v: _int(v) and v >= 0,
    "home_geo": _str,
}


def validate_envelope(ev):
    if not isinstance(ev, dict):
        raise Invalid(400, "MALFORMED_JSON")
    for k in ("session_id", "seq", "type", "ts", "received_at"):
        if k not in ev or ev[k] is None:
            raise missing()
    if not _str(ev["type"]):
        raise bad()
    if ev["type"] not in EVENT_FIELDS:
        raise Invalid(400, "UNKNOWN_TYPE")
    if not _str(ev["session_id"]):
        raise bad()
    if not _int(ev["seq"]) or ev["seq"] < 1:
        raise bad()
    t = parse_ts(ev["ts"])
    r = parse_ts(ev["received_at"])
    if t is None or r is None:
        raise bad()
    if r < t:
        raise bad()


def validate_ruleset(rs):
    if not isinstance(rs, dict):
        raise bad()
    for k in ("version", "default", "rules"):
        if k not in rs or rs[k] is None:
            raise missing()
    if not isinstance(rs["rules"], list) or not isinstance(rs["default"], dict):
        raise bad()
    d = rs["default"]
    if d.get("decision") not in DECISIONS or d.get("reason") not in REASONS:
        raise bad()
    for r in rs["rules"]:
        if not isinstance(r, dict):
            raise bad()
        for k in ("id", "priority", "enabled", "text"):
            if k not in r or r[k] is None:
                raise missing()
        if not _str(r["id"]) or not _int(r["priority"]) or not isinstance(r["enabled"], bool) or not _str(r["text"]):
            raise bad()


def validate_body(ev, session):
    """Type-specific fields. session may be None only for SESSION_START."""
    t = ev["type"]
    for k in EVENT_FIELDS[t]:
        _req(ev, k)
    if t == "SESSION_START":
        c = ev["config"]
        if not isinstance(c, dict):
            raise bad()
        for k in ("night_start", "night_end", "hold_capacity_per_hour", "gap_timeout_ms", "accounts", "rules"):
            _req(c, k)
        if parse_ts(c["night_start"]) is None or parse_ts(c["night_end"]) is None:
            raise bad()
        if not _int(c["hold_capacity_per_hour"]) or c["hold_capacity_per_hour"] < 0:
            raise bad()
        if not _int(c["gap_timeout_ms"]) or c["gap_timeout_ms"] < 0:
            raise bad()
        if not isinstance(c["accounts"], list):
            raise bad()
        for a in c["accounts"]:
            if not isinstance(a, dict):
                raise bad()
            for k in ("account_id", "customer_id", "balance"):
                _req(a, k)
            if not _str(a["account_id"]) or not _str(a["customer_id"]) or not _int(a["balance"]):
                raise bad()
        validate_ruleset(c["rules"])
        return
    if t == "RULES_UPDATE":
        validate_ruleset(ev["rules"])
        return
    if t == "SESSION_END":
        return
    if t == "ANALYST_VERDICT":
        if not _int(ev["ref_seq"]) or ev["ref_seq"] < 1:
            raise bad()
        if ev["verdict"] not in VERDICTS:
            raise bad()
        return
    # customer events
    _check_block(ev["customer"], CUSTOMER_SPEC)
    for k in EVENT_FIELDS[t]:
        if k in STRING_FIELDS and not _str(ev[k]):
            raise bad()
    if "amount" in EVENT_FIELDS[t]:
        if not _int(ev["amount"]) or ev["amount"] <= 0:
            raise bad()
    if t == "TRANSFER":
        if ev["rail"] not in RAILS:
            raise bad()
        cp = ev["counterparty"]
        if not isinstance(cp, dict):
            raise bad()
        for k in ("account_id", "bank", "name"):
            _req(cp, k)
        if "first_seen" not in cp:
            raise missing()
        if not _str(cp["account_id"]) or not _str(cp["bank"]) or not _str(cp["name"]):
            raise bad()
        fs = cp["first_seen"]
        if fs is not None and (not _str(fs) or not DATE_RE.match(fs)):
            raise bad()
        if fs is not None:
            from datetime import date
            try:
                date.fromisoformat(fs)
            except ValueError:
                raise bad()
    if t in ("TRANSFER", "MFS_CASHOUT"):
        if "memo" in ev and ev["memo"] is not None and not _str(ev["memo"]):
            raise bad()
    if t == "CARD_TXN":
        if ev["entry_mode"] not in ENTRY_MODES:
            raise bad()
        _check_block(ev["merchant"], {"id": _str, "category": _str, "country": _str})
    if t == "LOGIN":
        if not isinstance(ev["success"], bool):
            raise bad()
    if t == "BENEFICIARY_ADD":
        _check_block(ev["beneficiary"], {"account_id": _str, "bank": _str, "name": _str})
    # accounts
    if "account_id" in EVENT_FIELDS[t]:
        if ev["account_id"] not in session.accounts:
            raise Invalid(400, "UNKNOWN_ACCOUNT")
        if t == "TRANSFER" and ev["rail"] == "INTERNAL":
            if ev["counterparty"]["account_id"] not in session.accounts:
                raise Invalid(400, "UNKNOWN_ACCOUNT")
