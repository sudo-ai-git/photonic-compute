#!/usr/bin/env python3
"""photonic_evolution_auto.py — scheduled wrapper for the evolution pipeline.

Runs the deterministic evolve->verify->reason->commit pipeline plus the
reasoning report, then prints a concise summary to stdout (delivered verbatim
by the no-agent cron job, or saved for viewing).

Fully deterministic: no LLM required for the core pipeline; the `--enrich`
step (optional OpenRouter summary) is skipped here to keep the scheduled run
cheap and network-independent.
"""
import subprocess, sys, json, os, datetime

SCRIPTS = os.path.expanduser("~/Documents/photonic-compute/scripts")
REPORT = os.path.expanduser("~/photonic_evolution_report.json")
REASON  = os.path.expanduser("~/photonic_reasoning_report.json")

def run(cmd):
    r = subprocess.run(cmd, shell=True, cwd=SCRIPTS, capture_output=True, text=True)
    return r.returncode, (r.stdout or "") + (r.stderr or "")

ts = datetime.datetime.now().isoformat(timespec="seconds")
print(f"=== photonic evolution AUTO-RUN {ts} ===")

rc1, out1 = run("python3 photonic_evolution_pipeline.py --all")
if rc1 != 0:
    print("PIPELINE FAILED rc=%d" % rc1)
    print(out1[-1500:])
else:
    rc2, out2 = run("python3 photonic_evolution_reasoning.py --enrich")
    print("reasoning rc=%d" % rc2)

    # concise per-target summary from the report
    try:
        report = json.load(open(REPORT))
        for e in report.get("results", []):
            tgt = e.get("target", "?")
            rsn = e.get("reasoning") or {}
            matched = rsn.get("matched")
            score = e.get("best_score")
            if matched is not None:
                total = rsn.get("total", "?")
                print(f"  {tgt:12s} {matched}/{total} reasoned   score={score}")
            else:
                print(f"  {tgt:12s} (adder/config)        score={score}")
        print(f"  => {report.get('total_evolutions')} evolutions, "
              f"{report.get('consensus_committed')} consensus commits, "
              f"{report.get('state_committed')} state commits")
    except Exception as ex:
        print(f"  (summary parse failed: {ex})")

print("=== end auto-run ===")