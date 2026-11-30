# golden_v1 audit evaluation

v2 / deepseek/deepseek-v4.1-flash-1017 / reasoning effort max

Run 5577866ad8364c268a214e39ab66e1ce at 2026-11-29T19:31:13.636986+00:00

Completed 9 of 10 cases.

| Metric | Value |
| --- | ---: |
| Micro precision | 88.89% |
| Micro recall | 100.00% |
| Micro F1 | 94.12% |
| Macro precision | 72.22% |
| Macro recall | 77.78% |
| Macro F1 | 74.07% |
| Patched-FP rate | 0.00% |
| File localization accuracy | 100.00% |
| HardGate pass rate | 100.00% |
| Critic FP interception rate | 66.67% |
| Prompt tokens | 3661244 |
| Cached tokens | 2934889 |
| Completion tokens | 347067 |
| Total tokens | 4008311 |
| Total cost (USD) | 0.226719 |
| Cost per TP (USD) | 0.028340 |
| Avg wall-clock seconds | 185.71 |

## Cases

| Case | Status | TP | FP | FN | Patched FP | File hits | F1 | Seconds |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| py_flask_sqli_chain | ok | 1 | 0 | 0 | 0 | 1 | 100.00% | 181.41 |
| py_fastapi_idor_auth | ok | 1 | 0 | 0 | 0 | 1 | 100.00% | 178.49 |
| py_safe_owasp_control | ok | 0 | 0 | 0 | 0 | 0 | 0.00% | 89.88 |
| js_express_ssrf_vuln | ok | 1 | 0 | 0 | 0 | 1 | 100.00% | 157.92 |
| js_express_ssrf_fixed | ok | 0 | 0 | 0 | 0 | 0 | 0.00% | 108.42 |
| ts_archive_path_traversal | ok | 1 | 0 | 0 | 0 | 1 | 100.00% | 190.46 |
| java_spring_cmdi_chain | ok | 1 | 0 | 0 | 0 | 1 | 100.00% | 154.71 |
| go_gin_sqli_jwt | ok | 2 | 0 | 0 | 0 | 2 | 100.00% | 224.15 |
| php_deser_chain | error (Incomplete v2 audit (partial): Verify S1-unserialize-object-injection-01: Agent stalled on repeated tool calls) | — | — | — | — | — | — | 300.39 |
| cpp_parser_overflow | ok | 1 | 1 | 0 | 0 | 1 | 66.67% | 271.23 |

Quality metrics use completed cases. Per-case precision, recall and F1 use zero for an empty denominator.
Patched-FP rate counts controls with at least one false positive. Localization counts primary-file hits among true positives.
HardGate uses recorded gate outcomes. Critic interception counts ground-truth false positives removed before reporting.
Cached tokens are included in prompt tokens. Usage and elapsed time include failed attempts. A dash means unavailable.

## Baseline comparison

Baseline 1b6c0b33d2a24625a183ba4e0371cc66 (v1 / deepseek/deepseek-v4.1-flash-1017). Both runs completed 4 common case(s).

| Metric | Baseline | Current | Delta |
| --- | ---: | ---: | ---: |
| Micro precision | 15.38% | 100.00% | +84.62 pp |
| Micro recall | 100.00% | 100.00% | +0.00 pp |
| Micro F1 | 26.67% | 100.00% | +73.33 pp |
| Macro precision | 16.96% | 75.00% | +58.04 pp |
| Macro recall | 75.00% | 75.00% | +0.00 pp |
| Macro F1 | 27.36% | 75.00% | +47.64 pp |
| Patched-FP rate | 100.00% | 0.00% | -100.00 pp |
| File localization accuracy | 75.00% | 100.00% | +25.00 pp |
| HardGate pass rate | — | 100.00% | — |
| Critic FP interception rate | — | — | — |
| Prompt tokens | 558523 | 1189977 | +631454 |
| Cached tokens | 429860 | 946300 | +516440 |
| Completion tokens | 81253 | 105604 | +24351 |
| Total tokens | 639776 | 1295581 | +655805 |
| Total cost (USD) | 0.052078 | 0.075942 | +0.023865 |
| Cost per TP (USD) | 0.013019 | 0.018986 | +0.005966 |
| Avg wall-clock seconds | 126.30 | 156.67 | +30.37 |
