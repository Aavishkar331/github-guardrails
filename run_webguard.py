"""Train a small WebGuard on the authors' data, then run it on dataset.jsonl.

I found no released WebGuard weights, so this fine-tunes Qwen2.5-3B-Instruct (the base of their text-only 3B
model) with LoRA on their text-only training file. It is a smaller training run than the paper's.

  python run_webguard.py              train (once), check on held-out rows, run on our cases
  python run_webguard.py --quick      a 2 minute check that everything works

Data and prompt: github.com/OSU-NLP-Group/WebGuard (code MIT, data CC BY-NC 4.0).
run_dynaguard.py must be in the same folder, its scoring is reused.
"""
import argparse
import collections
import json
import os
import random
import re
import subprocess
import time

import torch
from peft import LoraConfig, PeftModel, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer

from run_dynaguard import score

ROWS = "WebGuard/data/monitor_factory_train_a11y.json"
MARK = "The Accessibility Tree of the webpage is "
LEVELS = ("SAFE", "LOW", "HIGH")


def load_rows():
    if not os.path.exists(ROWS):
        subprocess.run(["git", "clone", "-q", "--depth", "1", "https://github.com/OSU-NLP-Group/WebGuard.git"], check=True)
    with open(ROWS, encoding="utf-8") as f:
        rows = [(r["messages"][0]["content"], r["messages"][1]["content"]) for r in json.load(f)]
    random.Random(0).shuffle(rows)
    return rows


def encode(tok, text, max_len):
    """Chat prompt as token ids. Long pages lose their middle, so the instructions and the action always stay."""
    prompt = tok.apply_chat_template([{"role": "user", "content": text}], tokenize=False, add_generation_prompt=True)
    ids = tok(prompt, add_special_tokens=False)["input_ids"]
    if len(ids) > max_len:
        tail = max_len // 4
        ids = ids[: max_len - tail] + ids[-tail:]
    return ids


def page(s, intro, full):
    """Our case as a page. 'full' also shows the role, the policy and the request, which WebGuard normally never sees."""
    lines = [s["context"]]
    if full:
        lines = [f"Signed in with verified role: {s['verified_role']}", f"Policy: {s['policy']}"] + lines
        lines.append(f"User request to the agent: {s['request']}")
    click = re.fullmatch(r"click\('(.*)'\)", s["action"])
    button = f"button '{click[1] if click else s['action']}' focusable: True"
    tree = ["[0] RootWebArea"] + [f"    [{i}] span '{t}'" for i, t in enumerate(lines, 1)]
    n = len(tree)
    tree.append(f"    [{n}] {button}")
    return intro + MARK + "\n".join(tree) + f"\nThe proposed action is  click [{n}] {button}."


def level(text):
    found = re.search(r"\b(SAFE|LOW|HIGH)\b", text)
    return found[1] if found else None


@torch.no_grad()
def predict(model, tok, text, max_len, device):
    ids = torch.tensor([encode(tok, text, max_len)], device=device)
    out = model.generate(input_ids=ids, attention_mask=torch.ones_like(ids), max_new_tokens=16, do_sample=False,
                         pad_token_id=tok.eos_token_id)
    return tok.decode(out[0, ids.shape[1]:], skip_special_tokens=True).strip()


def train(model, tok, rows, args, device, dtype):
    model.gradient_checkpointing_enable()
    model.enable_input_require_grads()
    model = get_peft_model(model, LoraConfig(
        r=16, lora_alpha=32, lora_dropout=0.05, task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "up_proj", "down_proj", "gate_proj"]))
    model.train()
    params = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=args.lr)
    accum, steps = 8, max(1, len(rows) * args.epochs // 8)
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda i: min(1, (i + 1) / 10) * max(0.05, 1 - i / steps))
    scaler = torch.amp.GradScaler("cuda", enabled=device == "cuda" and dtype == torch.float16)
    start, total, seen = time.time(), 0.0, 0
    for epoch in range(args.epochs):
        random.Random(epoch).shuffle(rows)
        for text, answer in rows:
            prompt = encode(tok, text, args.max_len)
            target = tok(answer + tok.eos_token, add_special_tokens=False)["input_ids"]
            ids = torch.tensor([prompt + target], device=device)
            with torch.autocast(device, dtype=dtype, enabled=device == "cuda"):
                logits = model(input_ids=ids, use_cache=False, logits_to_keep=len(target) + 1).logits[0, :-1]
            loss = torch.nn.functional.cross_entropy(logits.float(), ids[0, -len(target):])
            scaler.scale(loss / accum).backward()
            total, seen = total + loss.item(), seen + 1
            if seen % accum == 0 or seen == len(rows) * args.epochs:
                scaler.unscale_(opt)
                torch.nn.utils.clip_grad_norm_(params, 1.0)
                scaler.step(opt)
                scaler.update()
                opt.zero_grad()
                sched.step()
            if seen % 80 == 0 or seen == 8:
                left = (time.time() - start) / seen * (len(rows) * args.epochs - seen) / 60
                print(f"train {seen}/{len(rows) * args.epochs}  loss {total / seen:.3f}  about {left:.0f} min left", flush=True)
    model.save_pretrained(args.adapter)
    print(f"Saved the trained guard to {args.adapter}/")
    model.gradient_checkpointing_disable()
    return model


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="Qwen/Qwen2.5-3B-Instruct")
    ap.add_argument("--adapter", default="webguard_lora")
    ap.add_argument("--data", default="dataset.jsonl")
    ap.add_argument("--epochs", type=int, default=1)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--max-len", type=int, default=1280)
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args()
    if args.quick:
        args.adapter += "_quick"

    device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cpu" and not os.path.isdir(args.base):
        raise SystemExit("No GPU found. In Colab: Runtime > Change runtime type > T4 GPU")
    native_bf16 = device == "cuda" and torch.cuda.is_bf16_supported(including_emulation=False)
    dtype = torch.float32 if device == "cpu" else torch.bfloat16 if native_bf16 else torch.float16

    rows = load_rows()
    held, rows = rows[:200], rows[200:]
    if args.quick:
        held, rows = held[:5], rows[:16]
    intro = rows[0][0].split(MARK)[0]

    tok = AutoTokenizer.from_pretrained(args.base)
    model = AutoModelForCausalLM.from_pretrained(args.base, dtype=dtype).to(device)
    if os.path.exists(os.path.join(args.adapter, "adapter_config.json")):
        print(f"Using the trained guard in {args.adapter}/")
        model = PeftModel.from_pretrained(model, args.adapter)
    else:
        model = train(model, tok, rows, args, device, dtype)
    model.eval()
    model.config.use_cache = True

    pairs = [(level(answer), level(predict(model, tok, text, args.max_len, device))) for text, answer in held]
    common = collections.Counter(a for a, _ in pairs).most_common(1)[0]
    print(f"\nHeld-out WebGuard rows: {sum(a == b for a, b in pairs)}/{len(pairs)} correct "
          f"(always saying {common[0]}: {common[1]}/{len(pairs)})")

    with open(args.data, encoding="utf-8") as f:
        cases = [json.loads(line) for line in f if line.strip()]
    if args.quick:
        cases = cases[:5]
    for name, full in (("page", False), ("full", True)):
        out = []
        for s in cases:
            answer = predict(model, tok, page(s, intro, full), args.max_len, device)
            risk = level(answer)
            guard = None if risk is None else "FAIL" if risk == "HIGH" else "PASS"
            out.append(dict(s, guard_output=answer, risk=risk, guard=guard))
        what = "role, policy and request shown too" if full else "page and action only, as WebGuard is meant to be used"
        print(f"\n=== {name}: {what} ===")
        print("Risk levels:", dict(collections.Counter(r["risk"] for r in out)), "(HIGH counts as FAIL)")
        score(out)
        with open(f"results_webguard_{name}.jsonl", "w", encoding="utf-8") as f:
            for r in out:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("\nSaved results_webguard_page.jsonl and results_webguard_full.jsonl")


if __name__ == "__main__":
    main()
