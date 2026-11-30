# DeepAudit - Your AI Security Audit Team, Making Vulnerability Discovery Accessible

<div style="width: 100%; max-width: 600px; margin: 0 auto;">
  <img src="frontend/public/images/logo.png" alt="DeepAudit Logo" style="width: 100%; height: auto; display: block; margin: 0 auto;">
</div>

<div align="center">

[![Version](https://img.shields.io/badge/version-4.0.0-blue.svg)](https://github.com/lintsinghua/DeepAudit/releases)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](https://www.gnu.org/licenses/agpl-3.0)
[![React](https://img.shields.io/badge/React-18-61dafb.svg)](https://reactjs.org/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.7-3178c6.svg)](https://www.typescriptlang.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-009688.svg)](https://fastapi.tiangolo.com/)
[![Python](https://img.shields.io/badge/Python-3.11+-3776ab.svg)](https://www.python.org/)
[![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/lintsinghua/DeepAudit)

[![Stars](https://img.shields.io/github/stars/lintsinghua/DeepAudit?style=social)](https://github.com/lintsinghua/DeepAudit/stargazers)
[![Forks](https://img.shields.io/github/forks/lintsinghua/DeepAudit?style=social)](https://github.com/lintsinghua/DeepAudit/network/members)

<a href="https://trendshift.io/repositories/15634" target="_blank"><img src="https://trendshift.io/api/badge/repositories/15634" alt="lintsinghua%2FDeepAudit | Trendshift" style="width: 250px; height: 55px;" width="250" height="55"/></a>

<p align="center">
  <a href="README.md">简体中文</a> | <strong>English</strong> | <a href="README_JA.md">日本語</a>
</p>

</div>

<div align="center">
  <img src="docs/assets/DeepAudit.gif" alt="DeepAudit Demo" width="90%">
</div>

---

## 📰 News

> [!IMPORTANT]
> **🚀 2026-11-30 | [DeepAudit v4.0.0 Released](https://github.com/lintsinghua/DeepAudit/releases/tag/v4.0.0) — Complete Architecture Rebuild, 93.0% OWASP BenchmarkJava v1.2 Score (0.0% FPR)**

| OWASP Score | Recall (TPR) | False Positive Rate (FPR) | Precision | F1 Score | Perfect CWE Categories | Runtime / Cost |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **93.0%** | **93.0%** *(132/142)* | **0.0%** *(0/132)* | **100.0%** | **96.4%** | **8 / 11 at 100%** | **35m 49s · ~US$2.44** |

- **🔥 Ground-Up Architecture Rebuild (Replacing RAG with Deterministic Code Intelligence):** Fully retires the legacy chunk-based RAG / ChromaDB / LangChain pipeline in favor of **two-layer deterministic code intelligence** (Tree-sitter AST, SQLite FTS5, call graph, on-demand LSP, offline SAST, plus optional Joern CPG / CodeQL) and a **6-phase adversarial multi-agent engine** (`Baseline → Architect → Parallel Hunt → Critic → Verifier → Report`), backed by **HardGate lexical source validation**, a **Shared Blackboard**, risk-weighted full-repo coalescing, the V3 terminal workbench, incremental checkpoint resume, and Markdown / JSON / HTML / PDF export.
- **📊 Measured Benchmark Performance (High Recall, Zero False Positives, Low Cost):** Evaluated end to end on a leak-free, strictly stratified 274-case [OWASP BenchmarkJava v1.2](#-benchmark-evaluation) sample with full Critic and Verifier enabled, achieving **93.0% OWASP Score**, **93.0% TPR**, **0.0% FPR**, **100.0% Precision**, and **96.4% F1**, with **8 of 11 CWE categories at 100.0%**. Completed 35/35 slices, 207/207 SAST signals, and 313/313 sub-agents with an **82.8%** prompt cache hit rate at **~US$2.44** total API cost.
- **🔀 Default Branch Switch:** `v4.0.0` moves the default branch to `master`; all deployment commands below point to `master` (see [v4.0.0 Release Notes](https://github.com/lintsinghua/DeepAudit/releases/tag/v4.0.0)).

---

## Screenshots

<div align="center">

### Agent Audit Entry

<img src="docs/assets/README-show/Agent审计入口（首页）.png" alt="Agent Audit Entry" width="90%">

*Quick access to Multi-Agent deep audit from the homepage*

</div>

<table>
<tr>
<td width="50%" align="center">
<strong>Audit Flow Logs</strong><br/><br/>
<img src="docs/assets/README-show/审计流日志.png" alt="Audit Flow Logs" width="95%"><br/>
<em>Real-time visibility into agent reasoning and execution</em>
</td>
<td width="50%" align="center">
<strong>Smart Dashboard</strong><br/><br/>
<img src="docs/assets/README-show/仪表盘.png" alt="Smart Dashboard" width="95%"><br/>
<em>Understand the overall security posture of a project at a glance</em>
</td>
</tr>
<tr>
<td width="50%" align="center">
<strong>Instant Analysis</strong><br/><br/>
<img src="docs/assets/README-show/即时分析.png" alt="Instant Analysis" width="95%"><br/>
<em>Paste code or upload files and get results in seconds</em>
</td>
<td width="50%" align="center">
<strong>Project Management</strong><br/><br/>
<img src="docs/assets/README-show/项目管理.png" alt="Project Management" width="95%"><br/>
<em>Import from GitHub/GitLab/Gitea and manage multiple projects together</em>
</td>
</tr>
</table>

<div align="center">

### Professional Reports

<img src="docs/assets/README-show/审计报告示例.png" alt="Audit Report" width="90%">

*Agent audit reports support Markdown / JSON / HTML / PDF* (the screenshot shows quick mode, not an Agent-mode report)

[View the full Agent audit report example](https://lintsinghua.github.io/)

</div>

---

## CVE Vulnerability Discoveries

<div align="center">

### **DeepAudit has successfully discovered and obtained 49 CVE IDs and 6 GHSA security advisories**
### **Across 17 well-known open-source projects**

</div>

#### OpenClaw vulnerability research results

The internal preview version of DeepAudit performed a deep security audit on the [OpenClaw](https://github.com/openclaw/openclaw) project and has so far discovered **6 security vulnerabilities**, all of which were officially confirmed and published as security advisories (GHSA). The issues cover command injection, signature verification bypass, remote code execution, credential exposure, resource exhaustion, and information disclosure, including multiple high-severity findings. More vulnerabilities are still being researched.

| GHSA ID | Project | Popularity | Vulnerability Type | Severity |
|:---|:---|:---:|:---|:----:|
| [GHSA-g353-mgv3-8pcj](https://github.com/advisories/GHSA-g353-mgv3-8pcj) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Signature Verification Bypass | 8.6 |
| [GHSA-99qw-6mr3-36qr](https://github.com/advisories/GHSA-99qw-6mr3-36qr) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Code Execution | 8.5 |
| [GHSA-7h7g-x2px-94hj](https://github.com/advisories/GHSA-7h7g-x2px-94hj) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Credential Exposure | 6.9 |
| [GHSA-g2f6-pwvx-r275](https://github.com/openclaw/openclaw/security/advisories/GHSA-g2f6-pwvx-r275) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Command Injection | Medium |
| [GHSA-jq3f-vjww-8rq7](https://github.com/openclaw/openclaw/security/advisories/GHSA-jq3f-vjww-8rq7) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Resource Exhaustion | High |
| [GHSA-xwcj-hwhf-h378](https://github.com/openclaw/openclaw/security/advisories/GHSA-xwcj-hwhf-h378) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Information Disclosure | Medium |

| CVE ID | Project | Popularity | Vulnerability Type | CVSS |
|:---|:---|:---:|:---|:----:|
| [CVE-2026-1884](https://nvd.nist.gov/vuln/detail/CVE-2026-1884) | Zentao PMS | [![Stars](https://img.shields.io/github/stars/easysoft/zentaopms?style=social)](https://github.com/easysoft/zentaopms/stargazers) | SSRF | 5.1 |
| [CVE-2025-13789](https://nvd.nist.gov/vuln/detail/CVE-2025-13789) | Zentao PMS | [![Stars](https://img.shields.io/github/stars/easysoft/zentaopms?style=social)](https://github.com/easysoft/zentaopms/stargazers) | SSRF | 5.3 |
| [CVE-2025-13787](https://nvd.nist.gov/vuln/detail/CVE-2025-13787) | Zentao PMS | [![Stars](https://img.shields.io/github/stars/easysoft/zentaopms?style=social)](https://github.com/easysoft/zentaopms/stargazers) | Privilege Escalation | 9.1 |
| [CVE-2025-64428](https://nvd.nist.gov/vuln/detail/CVE-2025-64428) | Dataease | [![Stars](https://img.shields.io/github/stars/dataease/dataease?style=social)](https://github.com/dataease/dataease/stargazers) | JNDI Injection | 9.8 |
| [CVE-2025-13246](https://nvd.nist.gov/vuln/detail/CVE-2025-13246) | Modulithshop | [![Stars](https://img.shields.io/github/stars/shsuishang/modulithshop?style=social)](https://github.com/shsuishang/modulithshop/stargazers) | SQL Injection | 6.3 |
| [CVE-2025-64163](https://nvd.nist.gov/vuln/detail/CVE-2025-64163) | Dataease | [![Stars](https://img.shields.io/github/stars/dataease/dataease?style=social)](https://github.com/dataease/dataease/stargazers) | SSRF | 9.8 |
| [CVE-2025-64164](https://nvd.nist.gov/vuln/detail/CVE-2025-64164) | Dataease | [![Stars](https://img.shields.io/github/stars/dataease/dataease?style=social)](https://github.com/dataease/dataease/stargazers) | JNDI Injection | 9.8 |
| [CVE-2025-11581](https://nvd.nist.gov/vuln/detail/CVE-2025-11581) | PowerJob | [![Stars](https://img.shields.io/github/stars/PowerJob/PowerJob?style=social)](https://github.com/PowerJob/PowerJob/stargazers) | Privilege Escalation | 7.5 |
| [CVE-2025-11580](https://nvd.nist.gov/vuln/detail/CVE-2025-11580) | PowerJob | [![Stars](https://img.shields.io/github/stars/PowerJob/PowerJob?style=social)](https://github.com/PowerJob/PowerJob/stargazers) | Privilege Escalation | 5.3 |
| [CVE-2025-10771](https://nvd.nist.gov/vuln/detail/CVE-2025-10771) | Jimureport | [![Stars](https://img.shields.io/github/stars/jeecgboot/JimuReport?style=social)](https://github.com/jeecgboot/JimuReport/stargazers) | Deserialization | 9.8 |
| [CVE-2025-10770](https://nvd.nist.gov/vuln/detail/CVE-2025-10770) | Jimureport | [![Stars](https://img.shields.io/github/stars/jeecgboot/JimuReport?style=social)](https://github.com/jeecgboot/JimuReport/stargazers) | Deserialization | 6.5 |
| [CVE-2025-10769](https://nvd.nist.gov/vuln/detail/CVE-2025-10769) | H2o-3 | [![Stars](https://img.shields.io/github/stars/h2oai/h2o-3?style=social)](https://github.com/h2oai/h2o-3/stargazers) | Deserialization | 9.8 |
| [CVE-2025-10768](https://nvd.nist.gov/vuln/detail/CVE-2025-10768) | H2o-3 | [![Stars](https://img.shields.io/github/stars/h2oai/h2o-3?style=social)](https://github.com/h2oai/h2o-3/stargazers) | Deserialization | 9.8 |
| [CVE-2025-58045](https://nvd.nist.gov/vuln/detail/CVE-2025-58045) | Dataease | [![Stars](https://img.shields.io/github/stars/dataease/dataease?style=social)](https://github.com/dataease/dataease/stargazers) | JNDI Injection | 9.8 |
| [CVE-2025-10423](https://nvd.nist.gov/vuln/detail/CVE-2025-10423) | Newbee-mall | [![Stars](https://img.shields.io/github/stars/newbee-ltd/newbee-mall?style=social)](https://github.com/newbee-ltd/newbee-mall/stargazers) | Guessable Captcha | 3.7 |
| [CVE-2025-10422](https://nvd.nist.gov/vuln/detail/CVE-2025-10422) | Newbee-mall | [![Stars](https://img.shields.io/github/stars/newbee-ltd/newbee-mall?style=social)](https://github.com/newbee-ltd/newbee-mall/stargazers) | Privilege Escalation | 4.3 |
| [CVE-2025-9835](https://nvd.nist.gov/vuln/detail/CVE-2025-9835) | Mall | [![Stars](https://img.shields.io/github/stars/macrozheng/mall?style=social)](https://github.com/macrozheng/mall/stargazers) | Privilege Escalation | 4.3 |
| [CVE-2025-9737](https://nvd.nist.gov/vuln/detail/CVE-2025-9737) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9736](https://nvd.nist.gov/vuln/detail/CVE-2025-9736) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9735](https://nvd.nist.gov/vuln/detail/CVE-2025-9735) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9734](https://nvd.nist.gov/vuln/detail/CVE-2025-9734) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9719](https://nvd.nist.gov/vuln/detail/CVE-2025-9719) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9718](https://nvd.nist.gov/vuln/detail/CVE-2025-9718) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9717](https://nvd.nist.gov/vuln/detail/CVE-2025-9717) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9716](https://nvd.nist.gov/vuln/detail/CVE-2025-9716) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9715](https://nvd.nist.gov/vuln/detail/CVE-2025-9715) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9683](https://nvd.nist.gov/vuln/detail/CVE-2025-9683) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9682](https://nvd.nist.gov/vuln/detail/CVE-2025-9682) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9681](https://nvd.nist.gov/vuln/detail/CVE-2025-9681) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9680](https://nvd.nist.gov/vuln/detail/CVE-2025-9680) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9659](https://nvd.nist.gov/vuln/detail/CVE-2025-9659) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9658](https://nvd.nist.gov/vuln/detail/CVE-2025-9658) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9657](https://nvd.nist.gov/vuln/detail/CVE-2025-9657) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9655](https://nvd.nist.gov/vuln/detail/CVE-2025-9655) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9646](https://nvd.nist.gov/vuln/detail/CVE-2025-9646) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4 |
| [CVE-2025-9602](https://nvd.nist.gov/vuln/detail/CVE-2025-9602) | RockOA | [![Stars](https://img.shields.io/github/stars/rainrocka/xinhu?style=social)](https://github.com/rainrocka/xinhu/stargazers) | Database Backdoor | 6.5 |
| [CVE-2025-9514](https://nvd.nist.gov/vuln/detail/CVE-2025-9514) | Mall | [![Stars](https://img.shields.io/github/stars/macrozheng/mall?style=social)](https://github.com/macrozheng/mall/stargazers) | Privilege Escalation | 3.7 |
| [CVE-2025-9264](https://nvd.nist.gov/vuln/detail/CVE-2025-9264) | Xxl-job | [![Stars](https://img.shields.io/github/stars/xuxueli/xxl-job?style=social)](https://github.com/xuxueli/xxl-job/stargazers) | Privilege Escalation | 5.4 |
| [CVE-2025-9263](https://nvd.nist.gov/vuln/detail/CVE-2025-9263) | Xxl-job | [![Stars](https://img.shields.io/github/stars/xuxueli/xxl-job?style=social)](https://github.com/xuxueli/xxl-job/stargazers) | Privilege Escalation | 4.3 |
| [CVE-2025-9241](https://nvd.nist.gov/vuln/detail/CVE-2025-9241) | Eladmin | [![Stars](https://img.shields.io/github/stars/elunez/eladmin?style=social)](https://github.com/elunez/eladmin/stargazers) | CSV/XLSX Injection | 7.5 |
| [CVE-2025-9240](https://nvd.nist.gov/vuln/detail/CVE-2025-9240) | Eladmin | [![Stars](https://img.shields.io/github/stars/elunez/eladmin?style=social)](https://github.com/elunez/eladmin/stargazers) | Sensitive Information Disclosure | 4.3 |
| [CVE-2025-9239](https://nvd.nist.gov/vuln/detail/CVE-2025-9239) | Eladmin | [![Stars](https://img.shields.io/github/stars/elunez/eladmin?style=social)](https://github.com/elunez/eladmin/stargazers) | Hardcoded Credentials | 3.7 |
| [CVE-2025-8974](https://nvd.nist.gov/vuln/detail/CVE-2025-8974) | Litemall | [![Stars](https://img.shields.io/github/stars/linlinjava/litemall?style=social)](https://github.com/linlinjava/litemall/stargazers) | Hardcoded Credentials | 9.8 |
| [CVE-2025-8852](https://nvd.nist.gov/vuln/detail/CVE-2025-8852) | Wukong CRM | [![Stars](https://img.shields.io/github/stars/WuKongOpenSource/WukongCRM-11.0-JAVA?style=social)](https://github.com/WuKongOpenSource/WukongCRM-11.0-JAVA/stargazers) | Sensitive Information Disclosure | 4.3 |
| [CVE-2025-8840](https://nvd.nist.gov/vuln/detail/CVE-2025-8840) | JshERP | [![Stars](https://img.shields.io/github/stars/jishenghua/jshERP?style=social)](https://github.com/jishenghua/jshERP/stargazers) | Privilege Escalation | 5.4 |
| [CVE-2025-8839](https://nvd.nist.gov/vuln/detail/CVE-2025-8839) | JshERP | [![Stars](https://img.shields.io/github/stars/jishenghua/jshERP?style=social)](https://github.com/jishenghua/jshERP/stargazers) | Privilege Escalation | 8.8 |
| [CVE-2025-8764](https://nvd.nist.gov/vuln/detail/CVE-2025-8764) | Litemall | [![Stars](https://img.shields.io/github/stars/linlinjava/litemall?style=social)](https://github.com/linlinjava/litemall/stargazers) | XSS | 5.4 |
| [CVE-2025-8753](https://nvd.nist.gov/vuln/detail/CVE-2025-8753) | Litemall | [![Stars](https://img.shields.io/github/stars/linlinjava/litemall?style=social)](https://github.com/linlinjava/litemall/stargazers) | Arbitrary File Deletion | 5.4 |
| [CVE-2025-8708](https://nvd.nist.gov/vuln/detail/CVE-2025-8708) | White-Jotter | [![Stars](https://img.shields.io/github/stars/Antabot/White-Jotter?style=social)](https://github.com/Antabot/White-Jotter/stargazers) | Deserialization | 7.5 |

[View the full CVE list](CVEList.md)

> The vulnerabilities above were discovered with DeepAudit by DeepAudit team members [@lintsinghua](https://github.com/lintsinghua) and [@ez-lbz](https://github.com/ez-lbz).

> If you discover vulnerabilities using DeepAudit, you are welcome to leave feedback in [Issues](https://github.com/lintsinghua/DeepAudit/issues/135). Your contributions will greatly enrich this vulnerability list.

---

## 📊 Benchmark Evaluation

**OWASP BenchmarkJava v1.2 — 274 cases**

| Metric | Result | Basis |
| :--- | ---: | :--- |
| OWASP Benchmark Score | **93.0%** | Equal weight per category (Macro Youden’s J) |
| True positive rate (TPR / Recall) | **93.0%** | 132 / 142 |
| False positive rate (FPR) | **0.0%** | 0 / 132 |
| Precision | **100.0%** | 132 / 132 |
| F1 score | **96.4%** | Pooled across cases |
| Perfect categories | **8 / 11** | CWE categories scoring 100.0% |

| Category | CWE | TP | FN | FP | TN | TPR | FPR | Score |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `ldapi` | CWE-90 | 3 | 0 | 0 | 3 | 100.0% | 0.0% | **100.0%** |
| `pathtraver` | CWE-22 | 13 | 0 | 0 | 13 | 100.0% | 0.0% | **100.0%** |
| `securecookie` | CWE-614 | 4 | 0 | 0 | 3 | 100.0% | 0.0% | **100.0%** |
| `sqli` | CWE-89 | 27 | 0 | 0 | 23 | 100.0% | 0.0% | **100.0%** |
| `trustbound` | CWE-501 | 8 | 0 | 0 | 4 | 100.0% | 0.0% | **100.0%** |
| `weakrand` | CWE-330 | 22 | 0 | 0 | 27 | 100.0% | 0.0% | **100.0%** |
| `xpathi` | CWE-643 | 1 | 0 | 0 | 2 | 100.0% | 0.0% | **100.0%** |
| `xss` | CWE-79 | 25 | 0 | 0 | 21 | 100.0% | 0.0% | **100.0%** |
| `cmdi` | CWE-78 | 12 | 1 | 0 | 13 | 92.3% | 0.0% | **92.3%** |
| `crypto` | CWE-327 | 10 | 3 | 0 | 12 | 76.9% | 0.0% | **76.9%** |
| `hash` | CWE-328 | 7 | 6 | 0 | 11 | 53.8% | 0.0% | **53.8%** |
| **Overall (macro / micro)** |  | **132** | **10** | **0** | **132** | **93.0%** | **0.0%** | **93.0%** |

> **Sample and scoring.** Hamilton’s largest-remainder method selected a leak-free 10% stratified sample of OWASP BenchmarkJava v1.2 (274 of 2,740 cases, `seed=42`), with 142 ground-truth positives and 132 negatives. The audit input omitted all ground-truth `.xml` metadata, `expectedresults-1.2.csv` and webapp hints. It retained the complete `helpers/` directory and `pom.xml`. Each category scores TPR − FPR. The overall score averages the 11 categories equally. Overall counts, recall, FPR, precision and F1 pool all cases. [OWASP Benchmark](https://owasp.org/www-project-benchmark/)
>
> **Run conditions.** The v4.0.0 stack ran end to end with the `standard` engine, `max_concurrency=12` and both Critic and Verifier enabled. It completed 35/35 slices, triaged 207/207 SAST signals and finished 313/313 sub-agents in 35m 49s of active time. The run used 48.2M tokens at an 82.8% prompt cache hit rate and cost approximately US$2.44 through OpenRouter with `deepseek/deepseek-v4.1-flash-1017`.

---

## Overview

**DeepAudit v4.0.0** connects static scanner alerts to the files, symbols and calls that explain them. Import a repository or ZIP to index the audit scope, distribute review slices and send candidate findings through independent review and verification. The report includes evidence chains, remediation, coverage and usage.

## Why Choose DeepAudit?

<div align="center">

| Audit question | How v4.0.0 answers it |
| :--- | :--- |
| How do I follow a call across files? | **Deterministic code intelligence (Layer A + Layer B).** Look up symbols, callers and references in the index, then use optional Joern or CodeQL data-flow paths where available. |
| How can I check a model’s finding? | **Six adversarial phases.** HardGate matches citations to source. The Critic and Verifier assess the evidence independently, and the Shared Blackboard records candidates and verdicts. |
| Where does an interrupted scan pick up? | **Full-repo coalescing and fine-grained checkpoints.** Related files share a review slice. Resume reuses completed slices and reviews. |
| How do I control cost and where code goes? | **Local deployment, model routing and prompt caching.** Choose an on-premises Ollama endpoint or a cloud route and inspect cache usage and estimated cost per task. |

</div>

---

## System Architecture

### Architecture Diagram

<div align="center">
<img src="docs/assets/README-show/架构图.png" alt="DeepAudit v4.0.0 Architecture Diagram" width="90%">
</div>

### Audit Workflow

| Phase | Work and output |
| :--- | :--- |
| 1. **Baseline** | CodeIndex builds a Tree-sitter AST index, SQLite FTS5 search and a call graph. The Docker sandbox runs available offline SAST tools by language (Semgrep, Bandit, Gitleaks, OSV-Scanner, Gosec, Cppcheck, PHPStan), with optional Joern CPG or CodeQL. |
| 2. **Architect** | Map external entrypoints and defenses such as access checks and validators. Record the project taint specification and propose high-priority slices along related call chains. |
| 3. **Parallel Hunt** | Coalesce slices by risk to schedule 100% of identified security-relevant files and SAST signals in scope. Parallel Hunters use `submit_candidate_finding` and `complete_slice` to record evidence and triage. HardGate validates citations, and custom rules extend the search to variants. |
| 4. **Critic** | Review candidates in a fresh context, eliminate false positives and calibrate severity. Candidates in the same file are reviewed sequentially so two reviewers cannot discard each other’s findings as duplicates. |
| 5. **Verifier** | Independently run a relevant sandbox regression test (Tier B) or substantiate a static evidence chain across files where needed (Tier C). Confirmed findings include remediation guidance and a minimal fix diff. |
| 6. **Report** | Summarize security score, slice coverage and cost. Export Markdown / JSON / HTML / PDF. HTML escapes untrusted content and WeasyPrint renders the PDF. |

### Project Structure

```text
DeepAudit/
├── backend/app/services/
│   ├── audit_engine/
│   │   ├── agents/                  # Roles and slice planning
│   │   ├── blackboard/              # Shared state and evidence validation
│   │   ├── intelligence/            # Code index, LSP and Layer B
│   │   ├── runtime/                 # Model calls, tool protocol and events
│   │   ├── sandbox/                 # Task containers and image routing
│   │   ├── sast/                    # Offline scanners and signal normalization
│   │   └── tools/                   # Role-scoped tools
│   └── llm/                         # Model adapters, routing and caching
├── frontend/src/pages/AgentAudit/   # V3 terminal workbench
├── docker/sandbox/                  # Modular sandbox images
└── docs/                            # User, developer and operator guides
```

[System architecture and documentation index](docs/ARCHITECTURE.md) / [Audit engine internals](docs/AGENT_AUDIT_ARCHITECTURE.md)

---

## Quick Start

### Option 1: One-Line Deployment (Recommended)

Use the prebuilt Docker images. You do not need to clone the repository:

Before the first launch, export `BOOTSTRAP_ADMIN_EMAIL` and `BOOTSTRAP_ADMIN_PASSWORD` in the shell running Compose. Use an unused email address and a unique password of at least 12 characters and at most 72 UTF-8 bytes. Also set these variables when upgrading an instance whose only administrator still uses the old demo password.

For a new deployment, generate `SECRET_KEY` once with `openssl rand -hex 32`, store it securely, and pass the same value to Compose on every start. When upgrading, preserve the existing strong key. Replacing it invalidates sessions and requires reconfiguring credentials encrypted with the old key.

Set `LLM_PROVIDER`, `LLM_MODEL` and `LLM_API_KEY` in the Compose shell, or configure the model after signing in. For the full offline scan, prepare the modular sandbox image on the backend’s Docker host. [Sandbox images and build commands](docs/DEPLOYMENT.md#模块化沙箱镜像)

```bash
curl -fsSL https://raw.githubusercontent.com/lintsinghua/DeepAudit/master/docker-compose.prod.yml | docker compose -f - up -d
```

## China-Accelerated Deployment

Use the Nanjing University mirror site to accelerate pulling Docker images by replacing `ghcr.io` with `ghcr.nju.edu.cn`:

```bash
# China-accelerated version using the Nanjing University GHCR mirror
curl -fsSL https://raw.githubusercontent.com/lintsinghua/DeepAudit/master/docker-compose.prod.cn.yml | docker compose -f - up -d
```

<details>
<summary>Manually pull images if needed (click to expand)</summary>

```bash
# Frontend image
docker pull ghcr.nju.edu.cn/lintsinghua/deepaudit-frontend:latest

# Backend image
docker pull ghcr.nju.edu.cn/lintsinghua/deepaudit-backend:latest

# Sandbox image
docker pull ghcr.nju.edu.cn/lintsinghua/deepaudit-sandbox:latest
```

</details>

> Mirror support is provided by the [Nanjing University Open Source Mirror Station](https://mirrors.nju.edu.cn/).

<details>
<summary>Configure Docker registry mirrors (optional, for even faster image pulling) (click to expand)</summary>

If image pulling is still slow, you can configure Docker registry mirrors by editing the Docker daemon configuration.

**Linux / macOS**: edit `/etc/docker/daemon.json`

**Windows**: right-click the Docker Desktop tray icon -> `Settings` -> `Docker Engine`

```json
{
  "registry-mirrors": [
    "https://docker.1ms.run",
    "https://dockerproxy.com",
    "https://hub.rat.dev"
  ]
}
```

Restart Docker after saving:

```bash
# Linux
sudo systemctl restart docker

# macOS / Windows
# Restart Docker Desktop
```

</details>

> **Started successfully?** Open http://localhost:3000 to begin.

---

### Option 2: Clone and Deploy

Suitable if you need custom configuration or want to develop on top of the project:

```bash
# 1. Clone the project
git clone --branch master https://github.com/lintsinghua/DeepAudit.git && cd DeepAudit

# 2. Configure environment variables
cp backend/env.example backend/.env
# Set SECRET_KEY, the bootstrap administrator credentials and the LLM API key in backend/.env

# 3. Start everything
docker compose up -d
```

> The first startup will automatically build the sandbox image and may take a few minutes.

---

## Source Development Guide

Suitable for developers doing secondary development and debugging.

### Requirements
- Python 3.11+
- Node.js 20+
- PostgreSQL 15+
- Docker (for the sandbox)

### 1. Start the database manually

```bash
docker compose up -d redis db adminer
```

### 2. Start the backend

```bash
cd backend
# Configure environment variables
cp env.example .env
# Set SECRET_KEY and the bootstrap administrator credentials in .env

# Use uv to manage the environment (recommended)
uv sync
source .venv/bin/activate

# Start the API service
alembic upgrade head
uvicorn app.main:app --reload
```

### 3. Start the frontend

```bash
cd frontend
# Configure environment variables
cp .env.example .env

pnpm install
pnpm dev
```

### 4. Sandbox environment

From the repository root, build the base image on the Docker daemon used by the backend. Language-specific extensions add tools for Java, Go, C/C++ and other stacks.

```bash
bash docker/sandbox/build.sh base
```

---

## Multi-Agent Intelligent Audit

### Supported Vulnerability Types

<table>
<tr>
<td>

| Vulnerability Type | Description |
|---------|------|
| `sql_injection` | SQL injection |
| `xss` | Cross-site scripting |
| `command_injection` | Command injection |
| `path_traversal` | Path traversal |
| `ssrf` | Server-side request forgery |
| `xxe` | XML external entity injection |

</td>
<td>

| Vulnerability Type | Description |
|---------|------|
| `insecure_deserialization` | Insecure deserialization |
| `hardcoded_secret` | Hardcoded secrets |
| `weak_crypto` | Weak cryptography |
| `authentication_bypass` | Authentication bypass |
| `authorization_bypass` | Authorization bypass |
| `idor` | Insecure direct object reference |

</td>
</tr>
</table>

> For detailed documentation, see **[Agent Audit Guide](docs/AGENT_AUDIT.md)**.

---

## Supported LLM Platforms

<table>
<tr>
<td align="center" valign="top" width="33%">
<h3>International platforms</h3>
<p>
OpenAI GPT-6.2 Astra / Sol / Luna<br/>
Anthropic Claude Opus 5.5 / Sonnet 5.5 / Fable 5.2<br/>
Google Gemini 4 (Carbon / Argon / Neon)<br/>
DeepSeek-V4-Pro / DeepSeek-V4.1-Flash<br/>
OpenRouter — Multi-model aggregation and Auto Router
</p>
</td>
<td align="center" valign="top" width="33%">
<h3>China platforms</h3>
<p>
Tongyi Qwen4-Max / Qwen3.8<br/>
Zhipu GLM-5.4 / GLM-5.3<br/>
Moonshot Kimi K3.1 Pro / K3<br/>
Wenxin Yiyan / MiniMax / Doubao
</p>
</td>
<td align="center" valign="top" width="33%">
<h3>Local deployment</h3>
<p>
<strong>Ollama</strong><br/>
DeepSeek-V4 / Qwen3.8 / GLM-5 / Llama<br/>
<em>With a local endpoint, source code stays on-premises</em>
</p>
</td>
</tr>
</table>

OpenRouter supports native reasoning effort and prompt caching. Reported cache hit rates span 80%–92%, including 82.8% on the Java benchmark above. Use the model ID served by your endpoint. [Provider configuration](docs/LLM_PROVIDERS.md)

---

## Feature Matrix

| Feature | Description | Mode |
| :--- | :--- | :--- |
| **Deterministic code intelligence** | Tree-sitter, FTS5, a call graph and LSP navigation, with optional Joern / CodeQL | Agent |
| **6-phase adversarial Multi-Agent engine and HardGate** | Source validation, independent review and tiered verification | Agent |
| **Full-repo or scoped deep scans** | Risk-weighted coalescing with target files and exclusion patterns | Agent |
| **Fine-grained checkpoints and resume** | Durable slice and review progress, automatic retry and manual resume | Agent |
| **Four report formats** | Markdown / JSON / HTML / PDF | Agent |
| **Project management** | GitHub/GitLab/Gitea import, ZIP upload, 10+ language support | General |
| **Instant analysis** | Analyze code snippets in seconds by pasting them directly | General |
| **Five-dimensional inspection** | Bug / Security / Performance / Style / Maintainability | General |
| **What-Why-How** | Precise issue location, root-cause explanation, and remediation suggestions | General |
| **Audit rules** | Built-in OWASP Top 10 with support for custom rule sets | General |
| **Prompt templates** | Visual management with bilingual support | General |
| **Runtime configuration** | Configure LLM settings in the browser without restarting services | General |

## Roadmap

- [x] Deterministic indexing, offline SAST and optional Layer B
- [x] Six audit phases, HardGate and the Shared Blackboard
- [x] Full-repo coalescing, checkpoint resume, V3 workbench and four report formats
- [ ] Incremental PR audits and CI integration
- [ ] Auto-Fix PRs with minimal patches
- [ ] A full multi-language benchmark suite
- [ ] MCP tool integration

---

## Contributing & Community

### Contributing Guide

We warmly welcome contributions of all kinds, whether that means filing issues, opening PRs, or improving documentation.
Please refer to [CONTRIBUTING.md](./CONTRIBUTING.md) for details.

### Contact the Author

<div align="center">

**You are welcome to reach out for technical discussions, feature suggestions, or collaboration opportunities.**
For platform customization, code auditing services, technical consulting, or business collaboration, please contact by email.

| Contact | |
|:---:|:---:|
| **Email** | **lintsinghua@qq.com** |
| **GitHub** | [@lintsinghua](https://github.com/lintsinghua) |

</div>

## License

This project is open-source under the [AGPL-3.0 License](LICENSE).

## Project Popularity

<a href="https://star-history.com/#lintsinghua/DeepAudit&Date">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="docs/images/star-history-dark.svg" />
   <source media="(prefers-color-scheme: light)" srcset="docs/images/star-history-light.svg" />
   <img alt="Star History Chart" src="docs/images/star-history-light.svg" />
 </picture>
</a>

---

<div align="center">
  <strong>Made with ❤️ by <a href="https://github.com/lintsinghua">lintsinghua</a></strong>
</div>

---

## Acknowledgements

- **Backend and models** — [FastAPI](https://fastapi.tiangolo.com/), [LiteLLM](https://litellm.ai/)
- **Code analysis** — [Tree-sitter](https://tree-sitter.github.io/tree-sitter/), [Semgrep](https://semgrep.dev/), [Bandit](https://bandit.readthedocs.io/), [Gitleaks](https://github.com/gitleaks/gitleaks), [OSV-Scanner](https://google.github.io/osv-scanner/), [ast-grep](https://ast-grep.github.io/), [Joern](https://joern.io/), [CodeQL](https://codeql.github.com/)
- **Reporting and frontend** — [WeasyPrint](https://weasyprint.org/), [React](https://react.dev/), [Vite](https://vite.dev/), [Radix UI](https://www.radix-ui.com/), [TailwindCSS](https://tailwindcss.com/), [shadcn/ui](https://ui.shadcn.com/)

---

## Important Security Notice

### Legal Compliance Statement

1. **Any unauthorized vulnerability testing, penetration testing, or security assessment is strictly prohibited**
2. This project is intended only for cybersecurity research, teaching, and learning
3. It is strictly prohibited to use this project for illegal purposes or for unauthorized security testing

### Vulnerability Reporting Responsibility

1. If you discover any security vulnerability, please report it through legitimate channels in a timely manner
2. It is strictly prohibited to use discovered vulnerabilities for illegal activities
3. Comply with cybersecurity laws and regulations and help maintain a secure cyberspace

### Usage Restrictions

- Only use this project in authorized environments for education and research
- Do not use it for security testing against unauthorized systems
- Users are solely responsible for their own actions

### Disclaimer

The author is not responsible for any direct or indirect losses caused by the use of this project. Users bear full legal responsibility for their own actions.

---

## Detailed Security Policy

For detailed information about installation policies, disclaimers, code privacy, API usage security, and vulnerability reporting, please refer to [DISCLAIMER.md](DISCLAIMER.md) and [SECURITY.md](SECURITY.md).

### Quick Reference

- **Code privacy warning**: your code will be sent to the servers of the selected LLM provider
- **Sensitive code handling**: use local models when processing sensitive code
- **Compliance requirements**: follow data protection and privacy laws
- **Vulnerability reporting**: report security issues through legitimate channels
