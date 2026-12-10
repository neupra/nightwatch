"""Built-in facts and features (Rule Language §1.5, §1.6 and the keyword table)."""
import re
from datetime import datetime, date, timedelta, timezone

DHAKA = timezone(timedelta(hours=6))

MISSING = object()  # sentinel: fact is missing

MONEY_OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")
MONEY_IN = ("SALARY_CREDIT", "REMITTANCE_IN")
OUT4 = MONEY_OUT

BUILTINS = {
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}


def get_path(obj, path):
    """event.<path> lookup. Missing or null -> MISSING. Arrays cannot be addressed."""
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return MISSING
    if cur is None or isinstance(cur, (list, dict)):
        return MISSING if cur is None else cur
    return cur


def tkey(v):
    """Hashable key where values of different JSON types differ (True != 1)."""
    if v is MISSING or v is None:
        return None
    return (type(v).__name__, v if not isinstance(v, (dict, list)) else repr(v))


# ---------------------------------------------------------------- feature specs
# kind: count | distinct | sum | max | mins_since | last
# key: path in event used as the shared key
# types: event types that count
# window: minutes (None for "latest earlier")
# inc: current event also counts if it qualifies
# filt: extra predicate on the past event
# field: for distinct / sum / max / last, the path whose value is used

def _f(kind, types, key, window=None, inc=False, filt=None, field=None):
    return dict(kind=kind, types=tuple(types), key=key, window=window, inc=inc, filt=filt, field=field)


def _failed(e):
    return e.get("success") is False


def _success(e):
    return e.get("success") is True


def _big(e):
    a = e.get("amount")
    return isinstance(a, int) and not isinstance(a, bool) and a >= 10000


def _small(e):
    a = e.get("amount")
    return isinstance(a, int) and not isinstance(a, bool) and a <= 100


def _newpayee(e):
    cp = e.get("counterparty")
    return not isinstance(cp, dict) or cp.get("first_seen") is None


FEATURES = {
    "f.agents_90m": _f("distinct", ["MFS_CASHOUT"], "account_id", 90, True, field="agent_id"),
    "f.bills_20m": _f("count", ["BILL_PAY"], "account_id", 20),
    "f.card_30m": _f("count", ["CARD_TXN"], "card_id", 30),
    "f.card_cnt_5m": _f("count", ["CARD_TXN"], "card_id", 5),
    "f.card_count_10m": _f("count", ["CARD_TXN"], "card_id", 10),
    "f.card_max_120m": _f("max", ["CARD_TXN"], "card_id", 120, True, field="amount"),
    "f.card_max_30m": _f("max", ["CARD_TXN"], "card_id", 30, field="amount"),
    "f.card_txn_15m": _f("count", ["CARD_TXN"], "card_id", 15),
    "f.cash_count_60m": _f("count", ["MFS_CASHOUT"], "customer.id", 60),
    "f.cash_max_45m": _f("max", ["MFS_CASHOUT"], "account_id", 45, field="amount"),
    "f.cashouts_10m": _f("count", ["MFS_CASHOUT"], "account_id", 10),
    "f.cp_senders_30m": _f("distinct", ["TRANSFER"], "counterparty.account_id", 30, True, field="account_id"),
    "f.cust_amt_60m": _f("sum", ["TRANSFER", "LOGIN"], "customer.id", 60, field="amount"),
    "f.dev_big_60m": _f("count", ["TRANSFER", "MFS_CASHOUT"], "device_id", 60, filt=_big),
    "f.dev_fail_30m": _f("count", ["LOGIN"], "device_id", 30, filt=_failed),
    "f.dev_people_60m": _f("distinct", ["LOGIN", "TRANSFER"], "device_id", 60, field="customer.id"),
    "f.devices_60m": _f("distinct", ["LOGIN"], "customer.id", 60, field="device_id"),
    "f.failed_25m": _f("count", ["LOGIN"], "customer.id", 25, filt=_failed),
    "f.last_memo": _f("last", ["TRANSFER"], "account_id", field="memo"),
    "f.last_out_memo": _f("last", ["TRANSFER", "MFS_CASHOUT"], "account_id", field="memo"),
    "f.last_reset_method": _f("last", ["PASSWORD_RESET"], "customer.id", field="method"),
    "f.mins_since_device_change": _f("mins_since", ["DEVICE_CHANGE"], "customer.id"),
    "f.mins_since_fail": _f("mins_since", ["LOGIN"], "customer.id", filt=_failed),
    "f.mins_since_login": _f("mins_since", ["LOGIN"], "customer.id", filt=_success),
    "f.mins_since_out": _f("mins_since", OUT4, "account_id"),
    "f.mins_since_reset": _f("mins_since", ["PASSWORD_RESET"], "customer.id"),
    "f.mins_since_sim_swap": _f("mins_since", ["SIM_SWAP"], "customer.id"),
    "f.new_device": _f("last", ["DEVICE_CHANGE"], "customer.id", field="new_device_id"),
    "f.out_cnt_60m": _f("count", OUT4, "account_id", 60),
    "f.out_new_sum_90m": _f("sum", ["TRANSFER"], "account_id", 90, filt=_newpayee, field="amount"),
    "f.out_sum_30m_inc": _f("sum", OUT4, "account_id", 30, True, field="amount"),
    "f.payers_60m": _f("distinct", ["TRANSFER"], "counterparty.account_id", 60, field="account_id"),
    "f.senders_15m": _f("distinct", ["TRANSFER"], "counterparty.account_id", 15, True, field="account_id"),
    "f.senders_to_cp_60m": _f("distinct", ["TRANSFER"], "counterparty.account_id", 60, True, field="account_id"),
    "f.small_card_10m": _f("count", ["CARD_TXN"], "card_id", 10, filt=_small),
    "f.tr_max_60m": _f("max", ["TRANSFER"], "account_id", 60, field="amount"),
}
for _n in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{_n}m"] = _f("count", ["LOGIN"], "customer.id", _n, filt=_failed)
for _n in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{_n}m"] = _f("count", OUT4, "account_id", _n)
for _n in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{_n}m"] = _f("sum", OUT4, "account_id", _n, field="amount")

KNOWN_FACTS = set(FEATURES) | BUILTINS


def is_known(name):
    return name in KNOWN_FACTS or (isinstance(name, str) and name.startswith("event.") and len(name) > 6)


TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")


def parse_ts(s):
    if not isinstance(s, str) or not TS_RE.match(s):
        return None
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def _num(v):
    return isinstance(v, int) and not isinstance(v, bool)


def compute_feature(name, ev, ev_t, history):
    """history: list of (event_dict, epoch_seconds) processed earlier, in seq order."""
    spec = FEATURES[name]
    kind = spec["kind"]
    key_val = get_path(ev, spec["key"])
    if key_val is MISSING or isinstance(key_val, (dict, list)):
        return MISSING
    kk = tkey(key_val)
    types = spec["types"]
    filt = spec["filt"]
    W = spec["window"]
    lo = ev_t - W * 60 if W is not None else None

    def qualifies(e):
        if e.get("type") not in types:
            return False
        kv = get_path(e, spec["key"])
        if kv is MISSING or tkey(kv) != kk:
            return False
        if filt is not None and not filt(e):
            return False
        return True

    if kind in ("mins_since", "last"):
        for e, t in reversed(history):
            if qualifies(e):
                if kind == "mins_since":
                    return int((ev_t - t) // 60)
                v = get_path(e, spec["field"])
                return MISSING if v is MISSING else v
        return MISSING

    items = []
    for e, t in history:
        if t < lo or t > ev_t:
            continue
        if qualifies(e):
            items.append(e)
    if spec["inc"] and qualifies(ev):
        items.append(ev)

    if kind == "count":
        return len(items)
    if kind == "distinct":
        s = set()
        for e in items:
            v = get_path(e, spec["field"])
            if v is not MISSING:
                s.add(tkey(v))
        return len(s)
    if kind == "sum":
        tot = 0
        for e in items:
            v = get_path(e, spec["field"])
            if _num(v):
                tot += v
        return tot
    if kind == "max":
        vals = [get_path(e, spec["field"]) for e in items]
        vals = [v for v in vals if _num(v)]
        return max(vals) if vals else MISSING
    return MISSING


def compute_builtin(name, ev, ev_t, ctx):
    """ctx: dict with balance_before, confirmed_fraud set, history."""
    etype = ev.get("type")
    if etype not in MONEY_OUT:
        return MISSING
    if name == "account.balance":
        return ctx["balance_before"]
    if name == "txn.hour":
        return datetime.fromtimestamp(ev_t, DHAKA).hour
    if name == "txn.geo_is_home":
        geo = ev.get("geo")
        if geo is None:
            return MISSING
        cust = ev.get("customer") or {}
        return geo == cust.get("home_geo")
    if name == "txn.amount_pct_of_monthly_avg":
        amt = ev.get("amount")
        avg = (ev.get("customer") or {}).get("avg_monthly_out")
        if not _num(amt) or not _num(avg):
            return MISSING
        return (amt * 100) // max(1, avg)
    if etype != "TRANSFER":
        return MISSING
    cp = ev.get("counterparty") or {}
    if name == "counterparty.is_new":
        return cp.get("first_seen") is None
    if name == "counterparty.first_seen_days":
        fs = cp.get("first_seen")
        if fs is None:
            return MISSING
        try:
            d0 = date.fromisoformat(fs)
        except (TypeError, ValueError):
            return MISSING
        d1 = datetime.fromtimestamp(ev_t, DHAKA).date()
        return (d1 - d0).days
    if name == "counterparty.confirmed_fraud":
        return tkey(cp.get("account_id")) in ctx["confirmed_fraud"]
    if name == "counterparty.mins_since_beneficiary_add":
        acc = cp.get("account_id")
        cid = (ev.get("customer") or {}).get("id")
        for e, t in reversed(ctx["history"]):
            if e.get("type") != "BENEFICIARY_ADD":
                continue
            if tkey((e.get("customer") or {}).get("id")) != tkey(cid):
                continue
            b = e.get("beneficiary") or {}
            if b.get("account_id") is not None and tkey(b.get("account_id")) == tkey(acc):
                return int((ev_t - t) // 60)
        return MISSING
    return MISSING


class FactContext:
    """Lazily computes and caches facts for one event."""

    def __init__(self, ev, ev_t, history, balance_before, confirmed_fraud):
        self.ev = ev
        self.t = ev_t
        self.ctx = dict(history=history, balance_before=balance_before, confirmed_fraud=confirmed_fraud)
        self.cache = {}

    def get(self, name):
        if name in self.cache:
            return self.cache[name]
        if not isinstance(name, str):
            v = MISSING
        elif name.startswith("event."):
            v = get_path(self.ev, name[6:])
        elif name in FEATURES:
            v = compute_feature(name, self.ev, self.t, self.ctx["history"])
        elif name in BUILTINS:
            v = compute_builtin(name, self.ev, self.t, self.ctx)
        else:
            v = MISSING
        if v is None:
            v = MISSING
        self.cache[name] = v
        return v
