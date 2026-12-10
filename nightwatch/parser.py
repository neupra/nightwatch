"""Deterministic fallback parser: desk English -> compiled rule (Rule Language §1.7 conventions).

Pipeline:
  1. protect quoted text values;
  2. read the outcome (decision / reason / freeze / stop) from its fixed words;
  3. cut the condition part out of the sentence(s);
  4. split it into atoms with a small grouping grammar (both/either/all of these/any one of these/N things/not);
  5. turn each atom into {fact, op, value} with a keyword matcher.
"""
import re

QUOTE_RE = re.compile(r'"([^"]*)"|“([^”]*)”')

REASONS = [
    (r"account takeover", "ACCOUNT_TAKEOVER"),
    (r"mule activity", "MULE_ACTIVITY"),
    (r"social engineering scam", "SOCIAL_ENGINEERING_SCAM"),
    (r"card testing", "CARD_TESTING"),
    (r"dormant reactivation", "DORMANT_REACTIVATION"),
    (r"no fraud reason", "NONE"),
]

NUMWORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}


class ParseError(Exception):
    pass


# --------------------------------------------------------------------------- outcome
def parse_outcome(t):
    low = t.lower()
    dec = None
    m = re.search(r"\b(approv\w*|hold|holds|held|holding|declin\w*)\b", low)
    if not m:
        raise ParseError("no decision")
    w = m.group(1)
    dec = "APPROVE" if w.startswith("approv") else "DECLINE" if w.startswith("declin") else "HOLD"
    reason = None
    for pat, code in REASONS:
        if re.search(pat, low):
            reason = code
            break
    if reason is None:
        raise ParseError("no reason")
    freeze = bool(re.search(r"\bfreez\w*\b[^.]{0,20}\baccount|\bfrozen\b", low))
    if re.search(r"\b(keep|keeps|keeping|continue|continues|continuing)\b[^.]{0,15}\bcheck\w*", low):
        stop = False
    elif re.search(r"(n['’]t|not|no)\b[^.]{0,25}\b(further|more|other|later)\s+rules?", low) or \
            re.search(r"\bfurther rules?\b", low):
        stop = True
    else:
        raise ParseError("no stop")
    return dec, reason, freeze and dec == "DECLINE", stop


OUTCOME_CLAUSE = re.compile(
    r"(?:,?\s*(?:and\s+|then\s+|so\s+|we\s+|should\s+|must\s+)*)?"
    r"(?:\b(?:approve|hold|decline)\b[^,.;:]*?(?:\bas (?:an? )?(?:account takeover|mule activity|social engineering scam|"
    r"card testing|dormant reactivation)|\bwith no fraud reason))"
    r"|(?:,?\s*(?:and\s+)?\bfreez\w* the account)"
    r"|(?:,?\s*(?:and\s+|then\s+)?(?:once that matches,?\s*|after that,?\s*)?(?:do not|don['’]t|never)\s+check any further rules?)"
    r"|(?:,?\s*(?:and\s+|then\s+)?keep checking the rest)",
    re.I)


def condition_text(t):
    """Remove outcome words, return the remaining condition text."""
    s = OUTCOME_CLAUSE.sub(" ⟂ ", t)
    # leading words introducing the condition
    parts = [p.strip(" ,.;") for p in s.split("⟂")]
    parts = [p for p in parts if re.search(r"[A-Za-z0-9§]", p)]
    cond = " ".join(parts)
    cond = re.sub(r"^\s*(?:if|when|whenever|in case|provided that|where)\b", "", cond, flags=re.I)
    cond = re.sub(r"\b(?:,\s*)?then\s*$", "", cond.strip(), flags=re.I)
    cond = re.sub(r"^(?:it\s+)?(?:when|if|whenever|where)\s+", "", cond.strip(), flags=re.I)
    cond = re.sub(r"\b(?:once that matches|this (?:applies|holds) when|it applies when)\b", " ", cond, flags=re.I)
    cond = re.sub(r"\s+(?:when|if)\s+", " ", " " + cond + " ", flags=re.I)
    return cond.strip(" ,.;")


# --------------------------------------------------------------------------- tokenising
KIND_WORDS = [
    (r"bill[- ]payments?|bills?", "BILL_PAY"),
    (r"card[- ]payments?|card transactions?", "CARD_TXN"),
    (r"mfs cash[- ]?outs?|cash[- ]?outs?", "MFS_CASHOUT"),
    (r"transfers?", "TRANSFER"),
    (r"(?:failed |successful )?log[- ]?ins?", "LOGIN"),
]
KIND_RE = "(?:" + "|".join(k for k, _ in KIND_WORDS) + ")"
KIND_LIST_RE = re.compile(
    r"\(?\s*(?:an?\s+|the\s+)?" + KIND_RE + r"(?:\s*(?:,\s*(?:or\s+|and\s+)?|\s+or\s+|\s+and\s+)(?:an?\s+|the\s+)?" + KIND_RE + r")+\s*\)?",
    re.I)


def kinds_in(text):
    ks = set()
    low = text.lower()
    for pat, k in KIND_WORDS:
        for m in re.finditer(r"\b(?:" + pat + r")\b", low):
            ks.add(k)
            low = low[:m.start()] + " " * (m.end() - m.start()) + low[m.end():]
    return ks


def _items(s, vals):
    out = []
    for m in re.finditer(r"§Q(\d+)§|(-?\d+)|\b(true|false|null)\b", s):
        if m.group(1) is not None:
            out.append(vals[int(m.group(1))])
        elif m.group(2) is not None:
            out.append(int(m.group(2)))
        else:
            out.append({"true": True, "false": False, "null": None}[m.group(3)])
    return out


def protect(text):
    vals = []

    def q(m):
        v = m.group(1) if m.group(1) is not None else m.group(2)
        vals.append(v)
        return f" §Q{len(vals) - 1}§ "

    t = QUOTE_RE.sub(q, text)
    kinds = []

    def kl(m):
        kinds.append(kinds_in(m.group(0)))
        return f" §K{len(kinds) - 1}§ "

    t = KIND_LIST_RE.sub(kl, t)
    lists = []
    item = r"(?:§Q\d+§|-?\d+|true|false|null)"
    sep = r"(?:\s*,\s*(?:and\s+|or\s+)?|\s+and\s+|\s+or\s+)"

    def ll(m):
        lst = [] if m.group("empty") else _items(m.group("items"), vals)
        lists.append(lst)
        return f" {m.group('op')} §L{len(lists) - 1}§ "

    t = re.sub(r"(?P<op>contains? any of|(?:is |are )?none of|(?:is |are )?one of)\s*(?:these|the following|the values|the following values)?\s*,?\s*(?:ignoring case)?\s*:?\s*"
               r"(?:(?P<empty>an empty list(?: of values| of strings)?(?:\s*,?\s*which is (?:never|always) true)?)|(?P<items>" + item + "(?:" + sep + item + ")*))",
               ll, t, flags=re.I)
    t = re.sub(r"\bmissing or null\b", "missing_or_null", t, flags=re.I)
    t = re.sub(r",?\s*\b(?:not counting|excluding|without counting|leaving out) (?:this|the current) (?:one|event|payment|transfer|transaction)\s*,?", " EXCLCUR ", t, flags=re.I)
    t = re.sub(r",?\s*\(?(?:with )?(?:this|the current) (?:one|event|payment|transfer|transaction) (?:not included|not counted|excluded|does not count|doesn['’]t count)\)?\s*,?", " EXCLCUR ", t, flags=re.I)
    t = re.sub(r",?\s*\b(?:including|counting|plus) (?:this|the current) (?:one|event|payment|transfer|transaction)\s*,?", " INCLCUR ", t, flags=re.I)
    t = re.sub(r",?\s*\b(?:with )?(?:this|the current) (?:one|event|payment|transfer|transaction) (?:included|counted|also counted|too|as well)\s*,?", " INCLCUR ", t, flags=re.I)
    t = re.sub(r",?\s*which is (?:always|never) true", " ", t, flags=re.I)
    t = re.sub(r"\bor\s+(more|less|fewer|greater|higher|lower|over|under|above|below)\b", r"or_\1", t, flags=re.I)
    t = re.sub(r"\s+", " ", t)
    return t, vals, kinds, lists


# --------------------------------------------------------------------------- grouping
def split_top(s, words):
    """Split s on connector words at depth 0 (no brackets used, so just regex)."""
    pat = r"\s*(?:,\s*)?\b(?:" + "|".join(words) + r")\b\s*|\s*;\s*|\s*,\s*"
    return [p for p in re.split(pat, s) if p and p.strip(" ,.")]


GROUP_HEAD = re.compile(
    r"^(?:(?:and|also|plus)\s+)?(?:on top of (?:both of |all of |each of )?(?:those|these|that|this)\s*,?\s*)?"
    r"(?P<head>both|either|all of these|all of the following|any one of these|any of these|any one of the following|"
    r"at least one of these|it is not the case that|(?P<n>two|three|four|five|six|\d+) things(?: come together| hold| are true| all hold)?|"
    r"(?:all|any) of an empty list of conditions(?: are met| is met)?(?:,? which is always true|,? which is never true)?)\s*:?\s*",
    re.I)


LISTS = []


def parse_group(s):
    """Parse a condition string into a condition dict (atoms are left as strings to be resolved later)."""
    s = s.strip(" ,.;:")
    s = re.sub(r"^(?:and|also|plus)\s+", "", s, flags=re.I)
    s = re.sub(r"^on top of (?:both of |all of |each of )?(?:those|these|that|this)\s*,?\s*", "", s, flags=re.I)
    m = GROUP_HEAD.match(s)
    if m and m.end() < len(s) or (m and "empty list" in m.group("head")):
        head = m.group("head").lower()
        rest = s[m.end():]
        if "empty list" in head:
            return ({"all": []} if head.startswith("all") else {"any": []}), rest
        if head.startswith("it is not the case"):
            inner, rest2 = parse_group(rest)
            return {"not": inner}, rest2
        if head == "both":
            a, r1 = parse_until(rest, r"\band\b", 1)
            b, r2 = parse_group(r1)
            return {"all": [a, b]}, r2
        if head == "either":
            a, r1 = parse_until(rest, r"\bor\b", 1)
            items = [a]
            r = r1
            while True:
                b, r = parse_group(r)
                items.append(b)
                mm = re.match(r"^\s*,?\s*or\b\s*", r, re.I)
                if not mm:
                    break
                r = r[mm.end():]
            return {"any": items}, r
        n = m.group("n")
        if n:
            cnt = NUMWORDS.get(n.lower()) or int(n)
            items = []
            r = rest
            for i in range(cnt):
                r = re.sub(r"^\s*,?\s*(?:and|or)?\s*", "", r, flags=re.I)
                it, r = parse_group(r)
                items.append(it)
            return {"all": items}, r
        kind = "all" if head.startswith("all") else "any"
        # list: items separated by commas / and / or until end
        items = []
        r = rest
        while r.strip(" ,.;"):
            r = re.sub(r"^\s*[,;]?\s*(?:and|or)?\s*", "", r, flags=re.I)
            it, r = parse_group(r)
            items.append(it)
        return {kind: items}, r
    # plain atom: up to next top-level connector
    m2 = re.search(r"\s*(?:[,;]\s*(?:and\s+|or\s+)?|\s+and\s+|\s+or\s+)", s)
    if not m2:
        return s, ""
    return s[:m2.start()], s[m2.start():]


def parse_until(s, sep, _):
    it, r = parse_group(s)
    mm = re.match(r"^\s*,?\s*" + sep + r"\s*", r, re.I)
    if not mm:
        raise ParseError("expected separator in " + s[:80])
    return it, r[mm.end():]


def parse_condition(s):
    items = []
    r = s
    joiner = "all"
    while r.strip(" ,.;"):
        mm = re.match(r"^\s*[,;]?\s*(and|or)?\s*", r, re.I)
        if mm and mm.group(1) and mm.group(1).lower() == "or":
            joiner = "any"
        r = r[mm.end():] if mm else r
        it, r = parse_group(r)
        items.append(it)
    if len(items) == 1:
        return items[0]
    return {joiner: items}


# --------------------------------------------------------------------------- atoms
def _num(s):
    return int(s)


def parse_list(s, vals):
    out = []
    for m in re.finditer(r"§Q(\d+)§|(-?\d+)|\b(true|false|null)\b", s):
        if m.group(1) is not None:
            out.append(vals[int(m.group(1))])
        elif m.group(2) is not None:
            out.append(int(m.group(2)))
        else:
            out.append({"true": True, "false": False, "null": None}[m.group(3)])
    return out


def parse_value(s, vals):
    s = s.strip(" ,.;")
    m = re.match(r"^(?:the string\s+)?§Q(\d+)§", s, re.I)
    if m:
        return vals[int(m.group(1))]
    m = re.match(r"^(?:the number\s+)?(-?\d+)", s, re.I)
    if m:
        return int(m.group(1))
    m = re.match(r"^(true|false|null)\b", s, re.I)
    if m:
        return {"true": True, "false": False, "null": None}[m.group(1).lower()]
    raise ParseError("no value: " + s[:60])


ENUMS = {
    "event.rail": {"npsb": "NPSB", "beftn": "BEFTN", "rtgs": "RTGS", "internal": "INTERNAL"},
    "event.customer.segment": {"students?": "STUDENT", "salaried": "SALARIED", "business": "BUSINESS",
                               "elderly": "ELDERLY", "expat[ -]famil(?:y|ies)": "EXPAT_FAMILY",
                               "general": "GENERAL"},
    "event.entry_mode": {"online": "ONLINE", "pos|point of sale|in[- ]store": "POS"},
    "event.verdict": {"fraud": "FRAUD", "legit\\w*": "LEGIT"},
}
AGE = [(r"18(?:-| to )25", "18-25"), (r"26(?:-| to )35", "26-35"), (r"36(?:-| to )45", "36-45"),
       (r"46(?:-| to )59", "46-59"), (r"60 or[ _]more|60 or[ _]over|60\+|60 and (?:over|above)", "60+")]


def window(a):
    m = re.search(r"(?:in|during|over|within|for)?\s*the\s+(?:last\s+|past\s+|previous\s+)?(\d+)\s+minutes?\s+"
                  r"(?:before|leading up to|prior to|up to)\s+(?:this|the current|it)\b(?:\s+(?:one|event|payment|transaction|transfer))?",
                  a, re.I)
    if not m:
        m = re.search(r"(?:in|during|over|within)\s+the\s+(?:last|past|previous)\s+(\d+)\s+minutes?", a, re.I)
    if m:
        return int(m.group(1)), a[:m.start()] + " " + a[m.end():]
    return None, a


def includes_current(a):
    if "EXCLCUR" in a:
        return False
    return "INCLCUR" in a or bool(re.search(r"(including|counting|plus|together with|along with) (this|the current)|"
                          r"(this|the current) (one|event|payment|transfer|cash-out|card payment)?\s*(included|counted|also counts|counts too|too)|"
                          r"(this one|the current one|this event) (?:also |itself )?count", a, re.I))


def resolve_op(a, vals, kinds):
    """Find operator + value inside an atom string. Returns (op, value, rest_text)."""
    low = a.lower()
    if "missing_or_null" in low:
        return "is_missing", None, a.replace("missing_or_null", " ")
    m = re.search(r"(contains? any of|none of|one of)\s*§L(\d+)§", a, re.I)
    if m:
        w = m.group(1).lower()
        op = "contains_any" if w.startswith("contain") else "not_in" if w.startswith("none") else "in"
        return op, LISTS[int(m.group(2))], a[:m.start()]
    m = re.search(r"contains? any of (?:these|the following)?,?\s*(?:ignoring case)?\s*:?\s*(.*)$", a, re.I)
    if m:
        lst = parse_list(m.group(1), vals) if "empty list" not in m.group(1).lower() else []
        return "contains_any", lst, a[:m.start()]
    m = re.search(r"\b(?:is |are )?(none|one) of (?:these|the following|an empty list of values)?\s*:?\s*(.*)$", a, re.I)
    if m and (("§Q" in m.group(2)) or re.search(r"-?\d|true|false|null", m.group(2)) or "empty list" in m.group(0).lower()):
        lst = [] if "empty list" in m.group(0).lower() else parse_list(m.group(2), vals)
        return ("not_in" if m.group(1).lower() == "none" else "in"), lst, a[:m.start()]
    m = re.search(r"\b(?:is not equal to|is something other than|is different from|does not equal|isn['’]t equal to|is not)\s+(.*)$", a, re.I)
    if m:
        try:
            return "neq", parse_value(m.group(1), vals), a[:m.start()]
        except ParseError:
            pass
    pats = [
        (r"\bno more than\s+(?:the number\s+)?(-?\d+)", "lte"),
        (r"\bat least\s+(?:the number\s+)?(-?\d+)", "gte"),
        (r"\b(?:more|greater|larger|bigger|higher) than\s+(?:the number\s+)?(-?\d+)", "gt"),
        (r"\b(?:less|fewer|smaller|lower) than\s+(?:the number\s+)?(-?\d+)", "lt"),
        (r"(?<![\w-])(-?\d+)\b(?:\s+[\w%'’-]+){0,4}?\s+or[ _](?:more|greater|higher|above|over)\b", "gte"),
        (r"(?<![\w-])(-?\d+)\b(?:\s+[\w%'’-]+){0,4}?\s+or[ _](?:less|fewer|lower|below|under)\b", "lte"),
    ]
    for p, op in pats:
        m = re.search(p, a, re.I)
        if m:
            return op, int(m.group(1)), a[:m.start()] + " " + a[m.end():]
    m = re.search(r"\b(?:is equal to|equals|is exactly|is|was|are|=)\s+((?:the string\s+|the number\s+)?(?:§Q\d+§|-?\d+\b|true\b|false\b|null\b))", a, re.I)
    if m:
        return "eq", parse_value(m.group(1), vals), a[:m.start()] + " " + a[m.end():]
    m = re.search(r"(§Q\d+§)", a)
    if m:
        return "eq", vals[int(m.group(1)[2:-1])], a[:m.start()] + " " + a[m.end():]
    return None, None, a


def has(a, *pats):
    return any(re.search(p, a, re.I) for p in pats)


EVENT_TYPE_WORDS = [
    (r"transfer", "TRANSFER"), (r"mfs cash[- ]?out|cash[- ]?out", "MFS_CASHOUT"), (r"card payment|card transaction", "CARD_TXN"),
    (r"bill payment", "BILL_PAY"), (r"salary credit", "SALARY_CREDIT"), (r"remittance", "REMITTANCE_IN"),
]


def identify(a, kinds, op):
    """Map an atom's descriptive text to a keyword."""
    W, a2 = window(a)
    kset = set()
    for m in re.finditer(r"§K(\d+)§", a2):
        kset |= kinds[int(m.group(1))]
    kset |= kinds_in(re.sub(r"§K\d+§", " ", a2))
    low = a2.lower()
    inc = includes_current(a)
    out4 = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
    outgoing = kset >= out4 or (has(low, r"outgoing payments?") and not kset - out4 and len(kset) != 1)
    distinct = has(low, r"\bdifferent\b|\bdistinct\b|\bunique\b|\bseparate\b")
    is_sum = has(low, r"\bsum\b|\btotal\b|\badded up\b|\bcombined\b|\baltogether\b")
    is_max = has(low, r"\blargest\b|\bbiggest\b|\bhighest\b|\bmaximum\b|\bmax\b|\blargest single\b")
    minutes_ago = has(low, r"minutes? ago|minutes? since|minutes? (?:have )?passed|minutes? (?:had )?(?:passed|elapsed)|how long ago|full minutes")
    failed = has(low, r"\bfail\w*|unsuccessful|wrong password|could not log|couldn['’]t log")
    payee = has(low, r"\bpayee\b|\brecipient\b|\breceiving account\b|\bbeneficiar")
    device = has(low, r"\bdevice\b|\bphone\b|\bhandset\b")
    card = has(low, r"\bcard\b|\bsame card\b") and not outgoing

    # ---- minutes since ...
    if minutes_ago and W is None:
        if has(low, r"\bsim\b"):
            return "f.mins_since_sim_swap"
        if has(low, r"device change|changed (?:the |their |his |her )?device|moved .*device|switched .*device|new device"):
            return "f.mins_since_device_change"
        if has(low, r"password|reset"):
            return "f.mins_since_reset"
        if has(low, r"beneficiar|added (?:this|the) payee|saved (?:this|the) payee|added .* as a payee"):
            return "counterparty.mins_since_beneficiary_add"
        if has(low, r"log\s?in|logged in|sign\w* in"):
            return "f.mins_since_fail" if failed else "f.mins_since_login"
        if outgoing or has(low, r"outgoing|payment"):
            return "f.mins_since_out"
    if has(low, r"first paid|first sent|first seen|days? (?:ago|since).*(?:first|paid)|first .*payee") and has(low, r"days?"):
        return "counterparty.first_seen_days"
    # ---- latest value
    if has(low, r"\bmemo\b") and has(low, r"\b(?:latest|last|previous|most recent|earlier)\b"):
        if "MFS_CASHOUT" in kset:
            return "f.last_out_memo"
        return "f.last_memo"
    if has(low, r"\bmethod\b|\bhow\b.*\breset\b") and has(low, r"latest|last|previous|most recent|earlier"):
        return "f.last_reset_method"
    if has(low, r"new device") and has(low, r"latest|last|most recent|previous|moved|changed|change"):
        return "f.new_device"
    # ---- windowed features
    if W is not None:
        if failed and has(low, r"log\s?in|logged|sign"):
            if device and not has(low, r"\bcustomer\b|\bthey\b|\btheir\b"):
                return "f.dev_fail_30m" if W == 30 else None
            if W == 25:
                return "f.failed_25m"
            return f"f.failed_logins_{W}m" if W in (20, 30, 45, 60) else None
        if distinct:
            dm = re.search(r"(?:different|distinct|unique|separate)\s+(\w+)", low)
            noun = dm.group(1) if dm else ""
            if noun.startswith("device"):
                return "f.devices_60m" if W == 60 else None
            if noun.startswith(("customer", "people", "person", "user")):
                return "f.dev_people_60m" if W == 60 else None
            if noun.startswith("agent"):
                return "f.agents_90m" if W == 90 else None
            if noun.startswith(("sender", "sending", "account", "payer", "paying", "source")):
                if W == 30:
                    return "f.cp_senders_30m"
                if W == 15:
                    return "f.senders_15m"
                if W == 60:
                    return "f.senders_to_cp_60m" if inc else "f.payers_60m"
                return None
            if has(low, r"agents?"):
                return "f.agents_90m" if W == 90 else None
            if has(low, r"customers?|people|persons?|users?"):
                return "f.dev_people_60m" if W == 60 else None
            if has(low, r"devices?"):
                return "f.devices_60m" if W == 60 else None
            if has(low, r"sender|sending account|accounts?|payers?"):
                if W == 30:
                    return "f.cp_senders_30m"
                if W == 15:
                    return "f.senders_15m"
                if W == 60:
                    return "f.senders_to_cp_60m" if inc else "f.payers_60m"
                return None
        if is_sum:
            if outgoing:
                if W == 30 and inc:
                    return "f.out_sum_30m_inc"
                return f"f.out_sum_{W}m" if W in (15, 30, 60, 90) else None
            if "LOGIN" in kset:
                return "f.cust_amt_60m" if W == 60 else None
            if has(low, r"never paid|new payee|first time|not paid before|no first|first_seen"):
                return "f.out_new_sum_90m" if W == 90 else None
            return None
        if is_max:
            if "CARD_TXN" in kset or card:
                return {120: "f.card_max_120m", 30: "f.card_max_30m"}.get(W)
            if "MFS_CASHOUT" in kset:
                return "f.cash_max_45m" if W == 45 else None
            if "TRANSFER" in kset:
                return "f.tr_max_60m" if W == 60 else None
            return None
        # counts
        if outgoing:
            if W == 60:
                return "f.out_cnt_60m"
            return f"f.out_count_{W}m" if W in (10, 15, 20, 25, 30) else None
        if kset == {"BILL_PAY"}:
            return "f.bills_20m" if W == 20 else None
        if kset == {"CARD_TXN"} or (card and not kset):
            if has(low, r"\b100\b|small|at most 100|100 (?:taka )?or less"):
                return "f.small_card_10m" if W == 10 else None
            return {30: "f.card_30m", 5: "f.card_cnt_5m", 10: "f.card_count_10m", 15: "f.card_txn_15m"}.get(W)
        if kset == {"MFS_CASHOUT"}:
            if has(low, r"\bcustomer\b|\bthey\b|\btheir\b") and not has(low, r"\baccount\b"):
                return "f.cash_count_60m" if W == 60 else None
            if W == 60 and not has(low, r"same account|this account"):
                return "f.cash_count_60m"
            return "f.cashouts_10m" if W == 10 else None
        if kset >= {"TRANSFER", "MFS_CASHOUT"} and has(low, r"10000"):
            return "f.dev_big_60m" if W == 60 else None
        return None
    # ---- built-ins
    if has(low, r"balance|could still spend|available"):
        return "account.balance"
    if has(low, r"\bhour\b|o['’]clock"):
        return "txn.hour"
    if has(low, r"percent|%|per ?cent|monthly average|average monthly") and has(low, r"amount|payment") and not has(low, r"^\s*(?:the )?customer['’]s average"):
        if has(low, r"percent|%|per ?cent|share|ratio"):
            return "txn.amount_pct_of_monthly_avg"
    if has(low, r"home") and has(low, r"made|from|place|where|location|city|district|geo") and not has(low, r"home (?:city|district|geo|location|town) (?:is|equals) (?:§Q|one of|none of|something|not)"):
        return "txn.geo_is_home"
    if has(low, r"confirmed|fraudster"):
        return "counterparty.confirmed_fraud"
    if has(low, r"never paid|not paid .* before|new payee|first time paying|never sent"):
        return "counterparty.is_new"
    # ---- event fields
    if has(low, r"average monthly|monthly average|avg monthly|monthly outgoing"):
        return "event.customer.avg_monthly_out"
    if has(low, r"account age|account (?:was )?opened|days old|age of the account|days since .*opened"):
        return "event.customer.account_age_days"
    if has(low, r"last active|last activ|since .* active|inactive|dormant for|days since .*activ"):
        return "event.customer.last_active_days"
    if has(low, r"home (?:city|district|geo|location|town)|usual city|usual district"):
        return "event.customer.home_geo"
    if has(low, r"segment"):
        return "event.customer.segment"
    if has(low, r"age band|age group|aged\b"):
        return "event.customer.age_band"
    if has(low, r"customer(?:['’]s)? id|customer identifier|customer number"):
        return "event.customer.id"
    if has(low, r"merchant") and has(low, r"categor|sells|kind"):
        return "event.merchant.category"
    if has(low, r"merchant") and has(low, r"country"):
        return "event.merchant.country"
    if has(low, r"merchant"):
        return "event.merchant.id"
    if has(low, r"biller|kind of bill|bill categor|type of bill"):
        return "event.biller_category"
    if has(low, r"entry mode|how the card was used"):
        return "event.entry_mode"
    if has(low, r"source country|country .* (?:remittance|came from|sent from)|remittance came from|came from"):
        return "event.source_country"
    if has(low, r"who paid the salary|salary source|source of the salary|employer|\bsource\b"):
        return "event.source"
    if has(low, r"\bmemo\b|\bnote\b|\bnarration\b|\breference text\b"):
        return "event.memo"
    if has(low, r"\brail\b"):
        return "event.rail"
    if has(low, r"agent"):
        return "event.agent_id"
    if has(low, r"payee['’]?s? bank|bank of the payee|receiving bank"):
        return "event.counterparty.bank"
    if has(low, r"payee['’]?s? name|name of the payee"):
        return "event.counterparty.name"
    if has(low, r"payee['’]?s? account|payee account"):
        return "event.counterparty.account_id"
    if has(low, r"\breset method|password was reset|how the password"):
        return "event.method"
    if has(low, r"\bold device"):
        return "event.old_device_id"
    if has(low, r"\bnew device"):
        return "event.new_device_id"
    if has(low, r"\bdevice\b"):
        return "event.device_id"
    if has(low, r"\bcard\b"):
        return "event.card_id"
    if has(low, r"\bamount\b|\btaka\b|\bsum\b|\bvalue\b"):
        return "event.amount"
    if has(low, r"\bgeo\b|\bcity\b|\bdistrict\b|\bplace\b|\blocation\b|\bmade from\b|\bmade in\b|\bwhere\b"):
        return "event.geo"
    if has(low, r"\baccount\b"):
        return "event.account_id"
    if has(low, r"event type|kind of event|type of event"):
        return "event.type"
    return None


def resolve_atom(a, vals, kinds):
    raw = a
    low = a.lower()
    # enum plain words
    for pat, v in AGE:
        if re.search(r"\baged?\s+" + pat, low) or re.search(r"age band (?:is )?" + pat, low):
            neg = bool(re.search(r"\bnot\b", low))
            return {"fact": "event.customer.age_band", "op": "neq" if neg else "eq", "value": v}
    m = re.search(r"\b(?:sent|made|paid|going|goes|done)\s+(?:by|over|via|through|on)\s+(npsb|beftn|rtgs|internal)\b", low)
    if m:
        neg = bool(re.search(r"\bnot\b", low[:m.start()]))
        return {"fact": "event.rail", "op": "neq" if neg else "eq", "value": m.group(1).upper()}
    mt = re.match(r"^\s*(?:it|this|the event|the payment)(?:['’]s| is| was)\s+(?:an?\s+|the\s+)?(?:(?:outgoing|incoming)\s+)?([\w -]+?)\s*$", low)
    if mt and "§" not in low:
        for p_, et in EVENT_TYPE_WORDS:
            if re.fullmatch(r"(?:" + p_ + r")s?", mt.group(1).strip()):
                return {"fact": "event.type", "op": "eq", "value": et}
    W, _ = window(a)
    a_op = a
    if re.search(r"\bnumber of\b|\bhow many\b|\bcount\b", low):
        a_op = re.sub(r"\b(?:of|worth|for|whose amount (?:is|was)|with (?:an )?amounts? of|with (?:an )?amounts? (?:of )?|each of|amounting to)\s+"
                      r"(?:at least\s+10000|10000(?:\s+taka)?\s+or[ _]more|at most\s+100|no more than\s+100|100(?:\s+taka)?\s+or[ _]less)(?:\s+taka)?",
                      " AMTFILTER ", a, flags=re.I)
    op, val, rest = resolve_op(a_op, vals, kinds)
    fact = identify(a, kinds, op)
    if op is None:
        # boolean facts said without a value, or event-type / enum statements
        for f, table in ENUMS.items():
            for p, v in table.items():
                if re.search(r"\b(?:" + p + r")\b", low) and (f != "event.customer.segment" or re.search(r"customer|segment", low)):
                    if f == "event.verdict":
                        continue
                    return {"fact": f, "op": "eq", "value": v}
        if re.search(r"^\s*(?:it|this)(?:['’]s| is| was)\s+(?:an?\s+)", low) and fact in (None, "counterparty.is_new", "event.amount"):
            for p, et in EVENT_TYPE_WORDS:
                if re.search(p, low) and fact is None:
                    return {"fact": "event.type", "op": "eq", "value": et}
        if fact in ("counterparty.is_new", "counterparty.confirmed_fraud", "txn.geo_is_home", "event.success"):
            neg = bool(re.search(r"\bnot\b|\bisn['’]t\b|\boutside\b|\baway from\b", low)) and fact != "counterparty.is_new"
            return {"fact": fact, "op": "eq", "value": not neg}
        if re.search(r"log\w* (?:in )?(?:succeeded|worked|was successful)", low):
            return {"fact": "event.success", "op": "eq", "value": True}
        raise ParseError("no operator in atom: " + raw[:100])
    if fact is None:
        if W is not None or re.search(r"score|risk|rating|velocity", low):
            fact = "undefined.unknown"
        else:
            raise ParseError("unknown fact in atom: " + raw[:100])
    # enums said in plain words after eq
    if isinstance(val, str) and fact in ENUMS:
        for p, v in ENUMS[fact].items():
            if re.fullmatch(p, val.lower()):
                val = v
    return {"fact": fact, "op": op, "value": val}


def resolve(cond, vals, kinds):
    if isinstance(cond, str):
        return resolve_atom(cond, vals, kinds)
    if "not" in cond:
        return {"not": resolve(cond["not"], vals, kinds)}
    k = "all" if "all" in cond else "any"
    return {k: [resolve(c, vals, kinds) for c in cond[k]]}


def flatten(c):
    if "all" in c or "any" in c:
        k = "all" if "all" in c else "any"
        items = []
        for x in c[k]:
            x = flatten(x)
            if k in x and len(x) == 1:
                items.extend(x[k])
            else:
                items.append(x)
        return {k: items}
    if "not" in c:
        return {"not": flatten(c["not"])}
    return c


import threading as _th
_LOCK = _th.Lock()


def parse_rule(text):
    with _LOCK:
        return _parse_rule(text)


def _parse_rule(text):
    dec, reason, freeze, stop = parse_outcome(QUOTE_RE.sub(" ", text))
    global LISTS
    t, vals, kinds, LISTS = protect(text)
    cond_s = condition_text(t)
    tree = parse_condition(cond_s)
    when = flatten(resolve(tree, vals, kinds))
    if "fact" in when:
        when = {"all": [when]}
    return {"when": when, "then": {"decision": dec, "reason": reason, "freeze": freeze}, "stop": stop}
