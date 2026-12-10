# Night Watch — Byte City Bank real-time rule engine

Mission 01 (online preliminary) of **Byte City AI Hackathon, RUET CSE Fest 2K27**.

One HTTP service with two endpoints:

| Method | Path      | What it does |
|--------|-----------|--------------|
| GET    | `/health` | `{"status":"ok"}` with HTTP 200 |
| POST   | `/decide` | One night event in → one decision out (Problem Statement §7, §8) |

## Setup & run

No third-party packages — only the Python standard library (Python 3.9+).

```bash
python3 server.py                 # listens on $PORT (default 8000)
curl localhost:8000/health        # {"status":"ok"}
```

Optional environment variables (the AI rule compiler):

| Variable | Meaning |
|----------|---------|
| `OPENAI_API_KEY` (or `LLM_API_KEY`) | Use an OpenAI-compatible chat API. `LLM_BASE_URL` (default `https://api.openai.com/v1`) and `LLM_MODEL` (default `gpt-4.1-mini`) select the provider/model, so Groq, OpenRouter, DeepSeek etc. also work. |
| `GEMINI_API_KEY` | Use Google Gemini (`LLM_MODEL`, default `gemini-2.5-flash`, thinking off). |
| `ANTHROPIC_API_KEY` | Use Anthropic Claude (`LLM_MODEL`, default `claude-haiku-4-5`). |
| `USE_LLM=0` | Force the deterministic parser only. |
| `LLM_TIMEOUT` | Seconds per LLM call (default 5.5). The whole ruleset must compile inside the 8 s request limit. |
| `DEBUG_LOG=1` | Log every request/response to stderr. |

Without any key the service still works, using the built-in deterministic parser.

### Tests

```bash
python3 server.py &
python3 tests/replay.py problem_set/Night_Watch_Night_0.json    # practice night P-03 → ALL PASS
python3 tests/edge_cases.py                                      # ordering, duplicates, validation, holds, verdicts, freeze
python3 tests/load.py problem_set/Night_Watch_Night_0.json 30    # 30 nights in parallel (isolation/concurrency)
python3 tests/parser_cases.py                                    # English → rule translations
```

## Tech stack

- Python 3 standard library only: `http.server.ThreadingHTTPServer`, `threading`, `json`, `urllib`.
- State is kept in memory per `session_id`; run **one** instance (no horizontal scaling).

## How it works

```
server.py               HTTP layer (/health, /decide); never crashes a request
nightwatch/validate.py  400 errors: MALFORMED_JSON, MISSING_FIELD, INVALID_FIELD, UNKNOWN_TYPE, UNKNOWN_ACCOUNT
nightwatch/engine.py    per-night state, in-order delivery, idempotency, decision pipeline (§10)
nightwatch/facts.py     built-in facts + every feature of the keyword table, computed from the night's history
nightwatch/rules.py     condition evaluation with the exact operator / missing / type rules (§1.3–1.4)
nightwatch/compiler.py  AI rule compiler (LLM) + validation + cache
nightwatch/parser.py    deterministic English → rule parser (fallback and cross-check)
```

**Ordering.** Each night has a `next_seq`. An event whose turn has come is processed immediately; a later one
waits (its HTTP request is held) until the missing seqs arrive. If the gap is not filled within
`config.gap_timeout_ms`, the missing seqs are given up and processing continues; a late copy then gets
`409 STALE_SEQ`. Duplicates get exactly the stored first answer (even after a rules update); the same seq with a
different payload gets `409 PAYLOAD_MISMATCH`. Invalid events (400) change nothing and do not take their turn.
Nights are fully isolated and run concurrently (one lock per night).

**Pipeline (money events).** Money in → credit, APPROVE. Money out → frozen? → funds? → rule engine →
hold capacity per Dhaka-clock hour → freeze action → apply money effect (debit, reserve, INTERNAL credit) and store.
Analyst verdicts release (FRAUD) or capture (LEGIT) open holds and mark FRAUD payees as confirmed fraudsters.

**Rule engine.** Enabled rules run in `(priority, id)` order; a matching `stop` rule ends evaluation. The final
decision is the most severe matched decision (DECLINE > HOLD > APPROVE); `reason_codes` are the matched rules'
reasons in evaluation order without duplicates (`["NONE"]` if none); the ruleset default applies when nothing matches.
`facts` echoes every built-in fact and feature read by an enabled rule (null when missing).

**Turning English into rules (the AI part).** Every rule text is compiled once and cached:
1. The deterministic parser reads the outcome words, splits the condition with the desk's grouping grammar
   ("both … and …", "either … or …", "three things: …", "it is not the case that …"), and maps each phrase to a
   keyword of the table (event kinds, key, window, count/sum/max/distinct/minutes-since, inclusion of the current event).
2. If an LLM key is configured, the LLM receives the whole Rule Language and keyword table plus few-shot examples
   and returns the compiled rule as JSON, which is validated (operators, value types, unknown names → missing).
3. If the two disagree, the LLM is asked once more to verify both drafts against the text and pick the correct one.
4. If nothing compiles, the rule is kept as never-matching and the ruleset is still ACKed (a 422 can never be the
   expected answer).

## AI tools used

- **Claude (Anthropic)** — AI coding assistant used to help write and test this code.
- **LLM API at runtime** (OpenAI / Gemini / Claude, whichever key is configured) — compiles the desk's English
  rules into exact rules.

## Credits

Python standard library only. Problem statement, rule language and practice night © RUET CSE Fest 2K27 organisers.
