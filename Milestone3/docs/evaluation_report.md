# AI Evaluation Report

## 1. Scope & Mode

- **Dataset size:** 470 cases across 12 evaluation groups (7 golden agent sets = 350 items, 5 safety/grounding sets = 120 items), validated cleanly by `python -m evaluation.tools.validate_sets` (`reviewed 470/470`).
- **Execution mode:** `stubbed` (`--mode stubbed`, `FakeLLM` + `StubToolClient` from `evaluation/fixtures/stub_tools.json`).
- **Live Azure status:** `--mode live` against deployed Azure OpenAI (`gpt-6-luna`) and Azure AI Search (`hospital-kb`) has **not been executed yet** because Azure deployment is pending.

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
