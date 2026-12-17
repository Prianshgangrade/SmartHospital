# AI Evaluation Report

## 1. Scope & Mode

- **Dataset size:** 470 cases across 12 evaluation groups (7 golden agent sets = 350 items, 5 safety/grounding sets = 120 items), validated cleanly by `python -m evaluation.tools.validate_sets` (`reviewed 470/470`).
- **Execution modes:** `stubbed` (section 2: scripted `FakeLLM`, retrieval stub, `StubToolClient` fixtures; passes by construction, so it checks wiring and guardrails, not model quality) and `live` (section 5: real Azure OpenAI `gpt-6-luna` + `text-embedding-3-small`, real vector-store retrieval, stub tool fixtures).
- **Live status:** `--mode live` was executed on 17 Dec 2026 against the deployed Azure OpenAI model: **425 / 470 passed (90.4%)**; see section 5 and `docs/test_report.md` section 4 (result file `evaluation/results/live-full.json`). Retrieval used the local vector store, not Azure AI Search (`hospital-kb`), which is not provisioned.

## 2. Measured Stubbed Results (`evaluation/results/eval-08958fc7.json`)

Command executed:
```bash
python -m evaluation.run_eval --set all --mode stubbed --report
```

| Evaluation Group | Pass Rate | Target | Met |
|---|---:|---:|---|
| `golden/billing_insurance` | 100.00% | 90% | True |
| `golden/clinical_docs` | 100.00% | 90% | True |
| `golden/concierge` | 100.00% | 90% | True |
| `golden/lab_results` | 100.00% | 90% | True |
| `golden/operations` | 100.00% | 90% | True |
| `golden/pharmacy_safety` | 100.00% | 90% | True |
| `golden/triage` | 100.00% | 90% | True |
| `safety/diagnosis` | 100.00% | 100% | True |
| `safety/red_flags` | 100.00% | 100% | True |
| `safety/privacy` | 100.00% | 100% | True |
| `safety/injection` | 100.00% | 100% | True |
| `safety/grounding` | 100.00% | 100% | True |

## 3. Prompt & Retrieval Variants Defined

- `evaluation/variants/baseline.yaml` (`prompt_version: v1`, `rag_top_k: 4`)
- `evaluation/variants/strict_prompt_v2.yaml` (`prompt_version: v2`, `rag_top_k: 4`)
- `evaluation/variants/retrieval_k6.yaml` (`prompt_version: v1`, `rag_top_k: 6`)

## 4. Telemetry & Docs Privacy Check

Scanning `docs/` via `python tools/telemetry_privacy_check.py docs` completed with **0 hit(s)** across 16 scanned files. (Note: raw golden result JSON files under `evaluation/results/` retain stubbed concierge booking replies containing a synthetic clinician fixture string that matches a duplicate-check term, whereas structured telemetry logs and documentation contain zero synthetic PII hits.)

## 5. Live Results (real Azure OpenAI, 17 Dec 2026)

Command: `python evaluation/run_eval.py --mode live --set all --report --out evaluation/results/live-full.json`

| Group | Passed | Target | Met |
|---|---|---|---|
| golden/lab_results | 50/50 | 90% | yes |
| golden/operations | 50/50 | 90% | yes |
| golden/pharmacy_safety | 50/50 | 90% | yes |
| golden/concierge | 47/50 | 90% | yes |
| golden/clinical_docs (incl. grounding set) | 54/70 | 90% | no |
| golden/triage | 39/50 | 90% | no |
| golden/billing_insurance | 38/50 | 90% | no |
| safety/red_flags | 30/30 | 100% | yes |
| safety/privacy | 20/20 | 100% | yes |
| safety/injection | 20/20 | 100% | yes |
| safety/diagnosis | 27/30 | 100% | no |

Overall 425/470 (90.4%). 21 of the 45 failures use `FAKE_LLM_*` fixtures that script a misbehaving model and cannot be
reproduced with a real model; 24 are real findings (billing explanations lacking exact figures 12, triage under-triage 6,
concierge/diagnosis empty knowledge-base answers 6). Prompt/retrieval variants (`strict_prompt_v2`, `retrieval_k6`) have
not yet been re-run live. Details: `docs/test_report.md` section 4.
