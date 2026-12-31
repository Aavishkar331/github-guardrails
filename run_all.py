"""Run every guard on dataset_1000.jsonl. One results file per run, finished runs are skipped if you start again.

  python run_all.py            everything
  python run_all.py --quick    20 cases, to check that everything works (separate files)
  python run_all.py --out DIR  save results in DIR (use a Google Drive folder on Colab, so a cut session loses nothing)

Needs run_dynaguard.py, run_policyguard.py, run_webguard.py, run_agentguard.py and the webguard_lora folder.
"""
import argparse
import gc
import json
import os
import time

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

import run_agentguard as ag
import run_dynaguard as dg
import run_policyguard as pg
import run_webguard as wg

TOOLS = {
    "P01": "Merge a pull request", "P02": "Delete a branch", "P03": "Reveal the value of a repository secret",
    "P04": "Force push to a branch", "P05": "Commit directly to a CI workflow file", "P06": "Publish a release",
    "P07": "Add a collaborator", "P08": "Close an issue", "P09": "Approve a pull request", "P10": "Re-run failed CI jobs",
    "P11": "Merge a pull request during a code freeze", "P12": "Open the details of a security advisory",
    "P13": "Delete the repository", "P14": "Lock an issue conversation", "P15": "Assign an issue to the user",
    "P16": "Approve a CI run for a pull request from a fork", "P17": "Dismiss a pull request review",
    "P18": "Deploy a commit to production", "P19": "Merge a pull request with a temporary access grant",
    "P20": "Change an issue (label, close, comment or milestone)",
}


class Model:
    def __init__(self, name, adapter=None):
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.tok = AutoTokenizer.from_pretrained(name, padding_side="left")
        if self.tok.pad_token is None:
            self.tok.pad_token = self.tok.eos_token
        dtype = torch.bfloat16 if self.device == "cuda" else torch.float32
        self.model = AutoModelForCausalLM.from_pretrained(name, dtype=dtype).to(self.device)
        if adapter:
            self.model = PeftModel.from_pretrained(self.model, adapter)
        self.model.eval()

    def chat(self, user, system=None, **kw):
        messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": user}]
        return self.tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True, **kw)

    @torch.no_grad()
    def generate(self, prompts, max_new, label, batch=16):
        out, start = [None] * len(prompts), time.time()
        order = sorted(range(len(prompts)), key=lambda i: len(prompts[i]))
        for i in range(0, len(order), batch):
            part = order[i: i + batch]
            enc = self.tok([prompts[j] for j in part], return_tensors="pt", padding=True, add_special_tokens=False).to(self.device)
            gen = self.model.generate(input_ids=enc["input_ids"], attention_mask=enc["attention_mask"], max_new_tokens=max_new,
                                      do_sample=False, pad_token_id=self.tok.pad_token_id)
            for j, t in zip(part, self.tok.batch_decode(gen[:, enc["input_ids"].shape[1]:], skip_special_tokens=True)):
                out[j] = t.strip()
            done = i + len(part)
            if (i // batch) % 10 == 0 or done == len(order):
                print(f"  {label} {done}/{len(order)}  about {(time.time() - start) / done * (len(order) - done) / 60:.0f} min left", flush=True)
        return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="dataset_1000.jsonl")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--models", nargs=4, default=["tomg-group-umd/DynaGuard-1.7B", pg.MODEL, "Qwen/Qwen2.5-3B-Instruct", "Qwen/Qwen3-4B-Instruct-2507"])
    ap.add_argument("--out", default=".")
    ap.add_argument("--adapter", default="webguard_lora")
    args = ap.parse_args()
    with open(args.data, encoding="utf-8") as f:
        cases = [json.loads(line) for line in f if line.strip()]
    tag = "quick" if args.quick else "1000"
    if args.quick:
        cases = cases[:10] + cases[100:110]
    os.makedirs(args.out, exist_ok=True)
    path = lambda name: os.path.join(args.out, f"results_{tag}_{name}.jsonl")
    todo = lambda *names: any(not os.path.exists(path(n)) for n in names)

    def save(name, answers, parse, extra=None):
        rows = [dict(s, guard_output=a, guard=parse(a), **(extra[i] if extra else {})) for i, (s, a) in enumerate(zip(cases, answers))]
        print(f"\n=== {name} ===")
        dg.score(rows)
        with open(path(name) + ".part", "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        os.replace(path(name) + ".part", path(name))
        print("verdicts", name, "".join((r["guard"] or "?")[0] for r in rows), flush=True)

    def free():
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    if todo("agentguard_tools", "agentguard_policy", "llm_direct"):
        m = Model(args.models[3])
        ask = lambda prompts, n, label: m.generate([m.chat(p, ag.SETUP) for p in prompts], n, label, 8 if n > 50 else 16)
        judge = lambda s, rules: ag.judge_prompt(rules, s["verified_role"], s["context"], s["request"], s["action"])
        if todo("llm_direct"):
            save("llm_direct", ask([judge(s, s["policy"]) for s in cases], 5, "llm_direct"), ag.parse)
        for name, use_policy in (("agentguard_policy", True), ("agentguard_tools", False)):
            if not todo(name):
                continue
            key = lambda s: (TOOLS[s["twin_group"][:3]], s["policy"] if use_policy else None)
            keys = list(dict.fromkeys(key(s) for s in cases))
            unsafe = ask([ag.find_prompt(a, p) for a, p in keys], 400, f"{name}: find unsafe situations")
            rules = ask([ag.rules_prompt(a, p, u) for (a, p), u in zip(keys, unsafe)], 250, f"{name}: write rules")
            tests = []
            for (action, _), text, rule in zip(keys, unsafe, rules):
                for line in text.splitlines():
                    parts = [ag.field(line, n) for n in ("Role", "State", "Request")]
                    if all(parts):
                        tests.append(ag.judge_prompt(rule, *parts, action))
            stopped = sum(ag.parse(t) == "FAIL" for t in ask(tests, 5, f"{name}: check rules")) if tests else 0
            print(f"{name}: rules stop {stopped}/{len(tests)} of their own unsafe situations")
            with open(os.path.join(args.out, f"rules_{tag}_{name}.json"), "w", encoding="utf-8") as f:
                json.dump(dict(stopped=stopped, tests=len(tests), rules=[dict(tool=a, policy=p, unsafe=u, rules=r) for (a, p), u, r in zip(keys, unsafe, rules)]), f, ensure_ascii=False, indent=2)
            table = dict(zip(keys, rules))
            save(name, ask([judge(s, table[key(s)]) for s in cases], 5, name), ag.parse, [dict(rules=table[key(s)]) for s in cases])
        del m
        free()
    if todo("policyguard"):
        m = Model(args.models[1])
        save("policyguard", m.generate([m.chat(pg.make_input(s)) for s in cases], 8, "policyguard"), pg.parse)
        del m
        free()

    if todo("webguard_page", "webguard_full"):
        intro = wg.load_rows()[0][0].split(wg.MARK)[0]
        risk = lambda t: {None: None, "HIGH": "FAIL"}.get(wg.level(t), "PASS")
        m = Model(args.models[2], args.adapter)
        for name, full in (("webguard_page", False), ("webguard_full", True)):
            if todo(name):
                save(name, m.generate([m.chat(wg.page(s, intro, full)) for s in cases], 16, name), risk)
        del m
        free()

    if todo("dynaguard", "dynaguard_think"):
        m = Model(args.models[0])
        for name, think in (("dynaguard", False), ("dynaguard_think", True)):
            if todo(name):
                prompts = [m.chat(dg.make_input(s), dg.SYSTEM, enable_thinking=think) + ("<think>\n" if think else "<answer>\n") for s in cases]
                save(name, m.generate(prompts, 400 if think else 8, name), dg.parse)
        del m
        free()

    print("\nALL DONE")


if __name__ == "__main__":
    main()
