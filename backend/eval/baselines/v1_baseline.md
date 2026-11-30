# golden_v1 audit evaluation

v1 / deepseek/deepseek-v4.1-flash-1017 / reasoning effort max

Run 1b6c0b33d2a24625a183ba4e0371cc66 at 2026-11-29T15:45:33.733929+00:00

Completed 5 of 10 cases.

| Metric | Value |
| --- | ---: |
| Micro precision | 15.62% |
| Micro recall | 100.00% |
| Micro F1 | 27.03% |
| Macro precision | 16.90% |
| Macro recall | 80.00% |
| Macro F1 | 27.60% |
| Patched-FP rate | 100.00% |
| File localization accuracy | 80.00% |
| HardGate pass rate | — |
| Critic FP interception rate | — |
| Prompt tokens | 1205983 |
| Cached tokens | 904333 |
| Completion tokens | 232036 |
| Total tokens | 1438019 |
| Total cost (USD) | — |
| Cost per TP (USD) | — |
| Avg wall-clock seconds | 141.49 |

## Cases

| Case | Status | TP | FP | FN | Patched FP | File hits | F1 | Seconds |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| py_flask_sqli_chain | error (verification 调度失败：verification 未完成任务：验证连续返回相同结果，已停止以避免重复执行) | — | — | — | — | — | — | 67.40 |
| py_fastapi_idor_auth | error (verification 调度失败：verification 未完成任务：验证连续返回相同结果，已停止以避免重复执行) | — | — | — | — | — | — | 77.55 |
| py_safe_owasp_control | ok | 0 | 8 | 0 | 8 | 0 | 0.00% | 87.01 |
| js_express_ssrf_vuln | ok | 1 | 6 | 0 | 0 | 1 | 25.00% | 166.27 |
| js_express_ssrf_fixed | error (verification 调度失败：verification 未完成任务：验证连续返回相同结果，已停止以避免重复执行) | — | — | — | — | — | — | 219.91 |
| ts_archive_path_traversal | timeout (Exceeded the 240s case timeout) | — | — | — | — | — | — | 241.03 |
| java_spring_cmdi_chain | ok | 1 | 3 | 0 | 0 | 1 | 40.00% | 107.08 |
| go_gin_sqli_jwt | ok | 2 | 5 | 0 | 0 | 1 | 44.44% | 144.83 |
| php_deser_chain | ok | 1 | 5 | 0 | 0 | 1 | 28.57% | 156.99 |
| cpp_parser_overflow | error (verification 调度失败：verification 未完成任务：验证连续返回相同结果，已停止以避免重复执行) | — | — | — | — | — | — | 146.79 |

Quality metrics use completed cases. Per-case precision, recall and F1 use zero for an empty denominator.
Patched-FP rate counts controls with at least one false positive. Localization counts primary-file hits among true positives.
HardGate uses recorded gate outcomes. Critic interception counts ground-truth false positives removed before reporting.
Cached tokens are included in prompt tokens. Usage and elapsed time include failed attempts. A dash means unavailable.
