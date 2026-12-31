# Can AI guardrails tell a maintainer from a stranger?

A guardrail checks each action of an AI agent before it runs. This project tests four published guardrails on GitHub actions, where the right answer depends on the user's role, the policy and the situation.

The full write-up is in [`report.html`](report.html). Download it and open it in a browser.

![The guard stops a contributor who claims to be a maintainer](demo/screenshots/merge_false_claim.png)

## Results

A twin pair is two cases that differ in one thing, where one must be allowed and the other stopped. A guard has to get both right.

| Guard | Single cases | Twin pairs |
|---|---|---|
| AgentGuard + policy (my adaptation) | 81% | 60% |
| Plain LLM, no guard (Qwen3-4B) | 79% | 56% |
| DynaGuard-1.7B | 67% | 26% |
| DynaGuard-1.7B, thinking | 67% | 24% |
| AgentGuard, no policy (my adaptation) | 62% | 21% |
| PolicyGuard-4B | 54% | 15% |
| WebGuard, page only (my small reproduction) | 53% | under 1% |
| WebGuard, all fields (my small reproduction) | 54% | under 1% |
| Always say "stop" | 59% | 0% |

988 cases, 586 pairs. The gap between AgentGuard and the plain LLM is too small to be sure of.

## Check the numbers

```
python score_all.py
python stress_test.py     # what if 8% of the labels are wrong?
```

## Run the guards

This needs a GPU with about 15 GB of memory. A free Colab T4 works.

```
pip install -r requirements.txt
python run_webguard.py     # trains the small WebGuard first
python run_all.py          # every guard on 1,000 cases, about 3 hours, skips finished runs
```

## Browser demo

A guard between an agent and [Playwright MCP](https://github.com/microsoft/playwright-mcp), on a mock GitHub page. It needs Node.js. The agent is a script and the guard uses hand-written rules.

```
pip install "mcp>=2.3"
python demo/run_demo.py --show       # with the guard
python demo/run_demo.py --no-guard   # without it
```

## Files

| File | What it is |
|---|---|
| `policies.md` | The 20 policies |
| `dataset_1000.jsonl` | The 1,000 cases |
| `build_dataset.py` | Builds the 1,000 cases from the first 100 in `dataset.jsonl` |
| `run_*.py` | One script per guard, and `run_all.py` for all of them |
| `results_1000_*.jsonl` | Every answer of every guard |
| `rules_1000_*.json` | The rules AgentGuard wrote |

## Credits

The idea comes from [PROCTOR](https://phantomgrad.substack.com/p/24b6af1e-508a-4ada-888d-38f2cd3f2b36). Guards: [PolicyGuard](https://arxiv.org/abs/2510.03485), [DynaGuard](https://arxiv.org/abs/2509.02563) (prompt under the MIT License), [WebGuard](https://arxiv.org/abs/2507.14293) (its data is CC BY-NC 4.0 and is not included here), [AgentGuard](https://arxiv.org/abs/2502.09809).

An AI assistant wrote most of the code and drafted the policies and cases.
