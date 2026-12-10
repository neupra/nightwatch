"""Run the practice night N times in parallel under different session ids (isolation / concurrency)."""
import json, sys, threading, copy, subprocess, tempfile, os
night = json.load(open(sys.argv[1])); N = int(sys.argv[2]) if len(sys.argv) > 2 else 20
base = sys.argv[3] if len(sys.argv) > 3 else "http://127.0.0.1:8000"
outs = []
def run(i):
    n = copy.deepcopy(night)
    for d in n["deliveries"]:
        d["event"]["session_id"] = f"LOAD-{os.getpid()}-{i}"
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False); json.dump(n, f); f.close()
    r = subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), "replay.py"), f.name, base], capture_output=True, text=True)
    outs.append(r.stdout.strip().splitlines()[-1])
ts = [threading.Thread(target=run, args=(i,)) for i in range(N)]
[t.start() for t in ts]; [t.join() for t in ts]
print(sum(o.startswith("ALL PASS") for o in outs), "/", N, "nights passed")
