---
source_id: kb-tariff-004
title: Insurance policy verification and pre-check rules
doc_type: tariff
source: CityCare Hospital knowledge base (synthetic)
url: https://kb.citycare.invalid/kb-tariff-004
---
# Insurance policy verification and pre-check rules

## Policy checks
An active insurance policy must cover the invoice date (`valid_from` to `valid_to`). Expired (`POLICY_EXPIRED`), inactive (`POLICY_INACTIVE`) or missing (`POLICY_MISSING`) policies block claim submission.

## Sum insured and amounts
The billed invoice total must not exceed the policy sum insured (`AMOUNT_ABOVE_SUM_INSURED`). Every invoice line must match recorded charges (`AMOUNT_MISMATCH`).
