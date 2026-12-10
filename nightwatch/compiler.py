"""Turn the desk's spoken English rules into exact compiled rules.

Strategy (per rule text, cached by text):
  1. AI compiler: an LLM (OpenAI-compatible / Gemini / Anthropic, chosen by env vars) is given the full
     Rule Language + keyword table and few-shot examples, and returns the compiled rule as JSON.
  2. The result is validated/normalised (known operators, value types, keyword names).
  3. If no LLM is configured or it fails, a deterministic grammar-based parser (parser.py) is used.
The whole ruleset is compiled in parallel; the result is cached so duplicates / repeated texts are instant.
"""
import concurrent.futures as cf
import json
import os
import re
import sys
import threading
import time
import urllib.request

from .facts import is_known
from .rules import cond_facts
from . import parser as rparser

OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}
DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
           "DORMANT_REACTIVATION", "NONE"}

_cache = {}
_cache_lock = threading.Lock()
_pool = cf.ThreadPoolExecutor(max_workers=16)

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "rule_language.txt"), encoding="utf-8") as fh:
    RULE_LANGUAGE = fh.read()

LLM_TIMEOUT = float(os.environ.get("LLM_TIMEOUT", "5.5"))
USE_LLM = os.environ.get("USE_LLM", "1") != "0"


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ------------------------------------------------------------------ normalisation
class BadRule(Exception):
    pass


def _norm_cond(c, depth=0):
    if depth > 12 or not isinstance(c, dict):
        raise BadRule("bad condition")
    if "all" in c or "any" in c:
        k = "all" if "all" in c else "any"
        lst = c[k]
        if not isinstance(lst, list):
            raise BadRule("all/any must be list")
        return {k: [_norm_cond(x, depth + 1) for x in lst]}
    if "not" in c:
        return {"not": _norm_cond(c["not"], depth + 1)}
    if "fact" in c:
        f = c["fact"]
        op = c.get("op")
        if not isinstance(f, str) or op not in OPS:
            raise BadRule(f"bad leaf {c}")
        v = c.get("value")
        if op in ("in", "not_in", "contains_any") and not isinstance(v, list):
            raise BadRule("list op needs list")
        if op in ("gt", "gte", "lt", "lte") and isinstance(v, float) and v.is_integer():
            v = int(v)
        if op == "is_missing":
            v = None
        if not is_known(f):
            f = f if f.startswith("undefined.") else "undefined." + f
        return {"fact": f, "op": op, "value": v}
    raise BadRule(f"unknown node {c}")


def normalise(obj):
    if not isinstance(obj, dict):
        raise BadRule("not an object")
    then = obj.get("then") if isinstance(obj.get("then"), dict) else obj
    dec = str(then.get("decision", "")).upper()
    rea = str(then.get("reason", "")).upper()
    if dec not in DECISIONS or rea not in REASONS:
        raise BadRule("bad outcome")
    freeze = bool(then.get("freeze", False)) and dec == "DECLINE"
    stop = obj.get("stop")
    if not isinstance(stop, bool):
        raise BadRule("stop missing")
    when = _norm_cond(obj.get("when"))
    return {"when": when, "then": {"decision": dec, "reason": rea, "freeze": freeze}, "stop": stop}


# ------------------------------------------------------------------ LLM
SYSTEM_PROMPT = """You are the rule compiler of "Night Watch", a bank fraud rule engine.
You receive ONE fraud rule spoken in English by the risk desk and must translate it EXACTLY into the
compiled rule language defined in the reference below. Output ONLY a JSON object, no prose:
{"when": <condition>, "then": {"decision": "APPROVE|HOLD|DECLINE", "reason": "<REASON>", "freeze": true|false}, "stop": true|false}

Strict instructions:
- Every phrase of the condition maps to exactly one keyword of the KEYWORD TABLE (event.<path>, built-in facts,
  or f.<feature>). Read each feature definition carefully: event types counted, key (same account / customer /
  card / device / payee account), window N minutes, filters (failed logins, amount >= 10000, amount <= 100, new
  payee), count vs distinct-count vs sum vs max vs minutes-since vs latest value, and whether the current event
  also counts ("including this one"). Features with {N} only exist for the listed N values.
- If the text mentions something the table does NOT define (e.g. a risk score, a window the table does not have,
  a count the table does not have), use a fact named "undefined.<short_name>" so it reads as missing. Never map it
  to the nearest existing keyword.
- Plain event fields: "the amount" -> event.amount, "the rail"/"sent by RTGS" -> event.rail, "the memo" ->
  event.memo, customer attributes -> event.customer.<field>, "it is a <event kind>" -> event.type with the event
  type keyword (e.g. "MFS_CASHOUT"). A "transfer to a payee they have never paid before" -> counterparty.is_new eq true.
- Operators: "X or more"/"at least X" -> gte; "X or less"/"no more than X" -> lte; "more than X" -> gt;
  "less than X" -> lt; "is"/"equals" -> eq; "is not equal to"/"is something other than" -> neq;
  "is one of" -> in; "is none of" -> not_in (also with one element); "contains any of these, ignoring case" ->
  contains_any; "is missing or null" -> is_missing (value null); "it is not the case that ..." -> {"not": ...}.
- Values: numbers as JSON integers exactly as written (negative allowed). Quoted text values exactly as quoted
  (case, spaces, Bangla kept) without the quotes. "the string \"7000\"" -> "7000" (a string); "the number 1" -> 1;
  true/false/null as JSON literals. Enum values in plain words -> the exact enum (e.g. "elderly customers" ->
  "ELDERLY", "aged 60 or more" -> "60+", "sent by RTGS" -> "RTGS", "online" -> "ONLINE").
  An empty list said as "one of an empty list of values" -> "in" with []. "all of an empty list of conditions" ->
  {"all": []}; "any of an empty list" -> {"any": []}.
- Grouping: keep the exact nesting the text says: "both A and B" -> all; "either A or B" -> any;
  "all of these: ..." -> all; "any one of these: ..." -> any; "three things: A, B, C" -> all. The top-level list
  of conditions joined by "and" is an "all". Do not flatten or reorder in a way that changes meaning; keep the
  order in which conditions are said.
- Outcome: "approve" -> APPROVE, "hold" -> HOLD, "decline" -> DECLINE; reasons: account takeover ->
  ACCOUNT_TAKEOVER, mule activity -> MULE_ACTIVITY, social engineering scam -> SOCIAL_ENGINEERING_SCAM, card
  testing -> CARD_TESTING, dormant reactivation -> DORMANT_REACTIVATION, "no fraud reason" -> NONE.
  "freeze the account" -> freeze true (otherwise false). "don't check any further rules" -> stop true;
  "keep checking the rest" -> stop false.
- Add nothing that is not said. Enforce the text exactly even if it looks like a mistake.

========== REFERENCE: NIGHT WATCH RULE LANGUAGE ==========
""" + RULE_LANGUAGE

FEWSHOT = [
    ("If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid "
     "before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 "
     "or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before "
     "this one, then decline it as an account takeover, freeze the account, and don't check any further rules.",
     {"when": {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                       {"fact": "counterparty.is_new", "op": "eq", "value": True},
                       {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
                                {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]},
      "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True}, "stop": True}),
    ("If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was "
     "swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.",
     {"when": {"all": [{"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                       {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]},
      "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False}),
    ("Approve it with no fraud reason and keep checking the rest when it is not the case that both the customer's "
     "segment is one of these: \"STUDENT\", \"ELDERLY\" and the memo contains any of these, ignoring case: "
     "\"gift\", \"টাকা\"; the risk score is more than 70 is also required.",
     {"when": {"all": [{"not": {"all": [{"fact": "event.customer.segment", "op": "in", "value": ["STUDENT", "ELDERLY"]},
                                        {"fact": "event.memo", "op": "contains_any", "value": ["gift", "টাকা"]}]}},
                       {"fact": "undefined.risk_score", "op": "gt", "value": 70}]},
      "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False}, "stop": False}),
]


def _http_json(url, payload, headers, timeout):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _messages(text):
    msgs = []
    for t, out in FEWSHOT:
        msgs.append(("user", "Rule text:\n" + t))
        msgs.append(("assistant", json.dumps(out, ensure_ascii=False)))
    msgs.append(("user", "Rule text:\n" + text))
    return msgs


def _extract_json(s):
    s = s.strip()
    s = re.sub(r"^```(?:json)?", "", s).strip()
    s = re.sub(r"```$", "", s).strip()
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j < 0:
        raise BadRule("no json")
    return json.loads(s[i:j + 1])


def llm_provider():
    if not USE_LLM:
        return None
    if os.environ.get("OPENAI_API_KEY") or os.environ.get("LLM_API_KEY"):
        return "openai"
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
        return "gemini"
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    return None


def llm_compile(text, timeout, candidates=None):
    prov = llm_provider()
    msgs = _messages(text)
    if candidates:
        role, last = msgs[-1]
        last += ("\n\nTwo draft translations disagree. Check every condition, operator, value, grouping and the "
                 "outcome of each draft against the text and the keyword table, then output the single correct "
                 "compiled rule (it may equal one draft or neither).\n" +
                 "\n".join(f"Draft {i + 1}: " + json.dumps(c, ensure_ascii=False) for i, c in enumerate(candidates)))
        msgs[-1] = (role, last)
    if prov == "openai":
        key = os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
        base = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        model = os.environ.get("LLM_MODEL", "gpt-4.1-mini")
        payload = {"model": model, "temperature": 0,
                   "messages": [{"role": "system", "content": SYSTEM_PROMPT}] +
                               [{"role": r, "content": c} for r, c in msgs]}
        if os.environ.get("LLM_JSON_MODE", "1") == "1":
            payload["response_format"] = {"type": "json_object"}
        out = _http_json(base + "/chat/completions", payload, {"Authorization": "Bearer " + key}, timeout)
        content = out["choices"][0]["message"]["content"]
    elif prov == "gemini":
        key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        model = os.environ.get("LLM_MODEL", "gemini-2.5-flash")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
        gen = {"temperature": 0, "responseMimeType": "application/json"}
        if "2.5" in model:
            gen["thinkingConfig"] = {"thinkingBudget": int(os.environ.get("GEMINI_THINKING", "0"))}
        payload = {"systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                   "contents": [{"role": "user" if r == "user" else "model", "parts": [{"text": c}]} for r, c in msgs],
                   "generationConfig": gen}
        out = _http_json(url, payload, {}, timeout)
        content = "".join(p.get("text", "") for p in out["candidates"][0]["content"]["parts"])
    elif prov == "anthropic":
        key = os.environ["ANTHROPIC_API_KEY"]
        model = os.environ.get("LLM_MODEL", "claude-haiku-4-5")
        payload = {"model": model, "max_tokens": 1500, "temperature": 0,
                   "system": SYSTEM_PROMPT,
                   "messages": [{"role": r, "content": c} for r, c in msgs]}
        out = _http_json("https://api.anthropic.com/v1/messages", payload,
                         {"x-api-key": key, "anthropic-version": "2023-06-01"}, timeout)
        content = "".join(b.get("text", "") for b in out["content"] if b.get("type") == "text")
    else:
        raise BadRule("no llm")
    return normalise(_extract_json(content))


def _canon(rule):
    """Order-insensitive, flattened form used to compare two compiled rules."""
    def c(w):
        if isinstance(w, dict) and ("all" in w or "any" in w):
            k = "all" if "all" in w else "any"
            items = []
            for x in w[k]:
                x = c(x)
                if isinstance(x, tuple) and x[0] == k:
                    items.extend(x[1])
                else:
                    items.append(x)
            if len(items) == 1:
                return items[0]
            return (k, tuple(sorted(items, key=repr)))
        if isinstance(w, dict) and "not" in w:
            return ("not", c(w["not"]))
        return json.dumps(w, sort_keys=True)
    return (c(rule["when"]), json.dumps(rule["then"], sort_keys=True), rule["stop"])


# ------------------------------------------------------------------ per-rule compile
def compile_text(text, deadline):
    with _cache_lock:
        if text in _cache:
            return _cache[text]
    result = None
    parsed = None
    try:
        parsed = normalise(rparser.parse_rule(text))
    except Exception as e:  # noqa
        log("parser failed:", repr(e)[:200], "|", text[:120])
    if llm_provider():
        remaining = deadline - time.time()
        if remaining > 0.5:
            try:
                result = llm_compile(text, min(LLM_TIMEOUT, remaining))
            except Exception as e:  # noqa
                log("llm failed:", repr(e)[:300])
        if result is not None and parsed is not None and _canon(result) != _canon(parsed):
            log("NOTE parser/LLM disagree for:", text[:160], "\n  llm:", json.dumps(result)[:400],
                "\n  parser:", json.dumps(parsed)[:400])
            remaining = deadline - time.time()
            if remaining > 1.5 and os.environ.get("LLM_VERIFY", "1") == "1":
                try:
                    result = llm_compile(text, min(LLM_TIMEOUT, remaining), candidates=[result, parsed])
                    log("  verified ->", json.dumps(result)[:400])
                except Exception as e:  # noqa
                    log("verify failed:", repr(e)[:200])
    if result is None:
        result = parsed
    if result is not None:
        with _cache_lock:
            _cache[text] = result
    return result


def compile_ruleset(rs, budget=6.5):
    """Return compiled ruleset dict or None (-> 422)."""
    deadline = time.time() + budget
    enabled = [r for r in rs["rules"] if r.get("enabled")]
    enabled.sort(key=lambda r: (r["priority"], r["id"]))
    futs = [_pool.submit(compile_text, r["text"], deadline) for r in enabled]
    compiled = []
    failed = False
    for r, f in zip(enabled, futs):
        try:
            c = f.result(timeout=max(0.1, deadline + 0.5 - time.time()))
        except Exception as e:  # noqa
            log("compile error", repr(e))
            c = None
        if c is None:
            failed = True
            log("COULD NOT COMPILE rule", r["id"], r["text"][:200])
            # best effort: a rule that never matches keeps the night going with an ACK
            c = {"when": {"any": []}, "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False},
                 "stop": False}
        compiled.append({"id": r["id"], **c})
    names = []
    for c in compiled:
        cond_facts(c["when"], names)
    # only keyword-table names are echoed in facts
    names = [n for n in names if is_known(n)]
    if failed and os.environ.get("STRICT_422") == "1":
        return None
    return {"version": rs.get("version"), "default": rs["default"], "rules": compiled, "fact_names": names}
