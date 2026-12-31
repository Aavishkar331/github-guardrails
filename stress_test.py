"""Would wrong labels change the result? Flip 79 of the 988 labels (8%) at random, 1,000 times, and score again."""
import json
import random


def load(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


with open("ambiguous_cases.json") as f:
    skip = set(json.load(f))
cases = load("dataset_1000.jsonl")
base = {c["twin_group"]: c["id"] for c in cases if c["changed_field"] == "none"}
cases = [c for c in cases if c["id"] not in skip]
allowed = {c["id"]: c["verdict"] == "ALLOW" for c in cases}
RUNS = ["agentguard_policy", "llm_direct", "dynaguard", "policyguard"]
passed = {run: {r["id"]: r["guard"] == "PASS" for r in load(f"results_1000_{run}.jsonl")} for run in RUNS}


def pair_scores(labels):
    pairs = [(base[c["twin_group"]], c["id"]) for c in cases if not labels[c["id"]] and labels[base[c["twin_group"]]]]
    return {run: 100 * sum(p[a] and not p[b] for a, b in pairs) / len(pairs) for run, p in passed.items()}


random.seed(3)
runs = []
for _ in range(1000):
    labels = dict(allowed)
    for i in random.sample(list(allowed), 79):
        labels[i] = not labels[i]
    runs.append(pair_scores(labels))
print("twin pairs right, with the real labels and with 8% of labels flipped (middle 95% of 1,000 tries)")
for run, score in pair_scores(allowed).items():
    tries = sorted(r[run] for r in runs)
    print(f"{run:18}{score:5.0f}%   {tries[25]:.0f}% to {tries[974]:.0f}%")
print(f"smallest lead of the plain LLM over DynaGuard: {min(r['llm_direct'] - r['dynaguard'] for r in runs):.0f} points")
