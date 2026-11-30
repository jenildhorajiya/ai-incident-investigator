# ADR 0007 · Held-out checkout incident evaluation

**Status** Accepted

Use seed 73 for the first held-out capture set and keep seed 42 for development. Evaluate the recorded captures by manifest hash and store the scenario labels on the evaluator side. The model receives the same general incident question and classification options for every scenario. Fresh seed and capture IDs exercise workload variation within the same six fault templates.

Use a fixed bundle for rules and single-pass comparison, and the existing bounded telemetry graph for adaptive investigation. Record window and snapshot differences so the results can be interpreted in context. Keep runbook retrieval metrics separate from incident scoring. The support rubric checks whether cited telemetry contains a signature for the proposed cause. Root-cause accuracy separately checks the held-out label.

Make paid runs explicit and retain failures and budget reservations in versioned artifacts. Use credentials only for opted-in Responses requests. Credential-free CI runs the benchmark on fresh captures and exercises model-dependent paths with deterministic fixtures.
