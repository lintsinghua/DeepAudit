# DeepAudit - 人人拥有的 AI 审计战队，让漏洞挖掘触手可及 🦸‍♂️

<div style="width: 100%; max-width: 600px; margin: 0 auto;">
  <img src="frontend/public/images/logo.png" alt="DeepAudit Logo" style="width: 100%; height: auto; display: block; margin: 0 auto;">
</div>

<div align="center">

[![Version](https://img.shields.io/badge/version-4.0.7-blue.svg)](https://github.com/lintsinghua/DeepAudit/releases)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](https://www.gnu.org/licenses/agpl-3.0)
[![React](https://img.shields.io/badge/React-18-61dafb.svg)](https://reactjs.org/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.7-3178c6.svg)](https://www.typescriptlang.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-009688.svg)](https://fastapi.tiangolo.com/)
[![Python](https://img.shields.io/badge/Python-3.11+-3776ab.svg)](https://www.python.org/)

[![Stars](https://img.shields.io/github/stars/lintsinghua/DeepAudit?style=social)](https://github.com/lintsinghua/DeepAudit/stargazers)
[![Forks](https://img.shields.io/github/forks/lintsinghua/DeepAudit?style=social)](https://github.com/lintsinghua/DeepAudit/network/members)

<a href="https://trendshift.io/repositories/15634" target="_blank"><img src="https://trendshift.io/api/badge/repositories/15634" alt="lintsinghua%2FDeepAudit | Trendshift" style="width: 250px; height: 55px;" width="250" height="55"/></a>

<p align="center">
  <a href="README.md">English</a> | <strong>简体中文</strong> | <a href="README_JA.md">日本語</a>
</p>

</div>

<div align="center">
  <img src="docs/assets/DeepAudit.gif" alt="DeepAudit Demo" width="90%">
</div>

## 📰 News

> [!IMPORTANT]
> **2026-11-30｜[DeepAudit v4.0.0 正式发布](https://github.com/lintsinghua/DeepAudit/releases/tag/v4.0.0) — 底层架构彻底重构**

详情见：[评测实验](#-基准评测表现)

| OWASP 综合得分 | 召回率 (TPR) | 误报率 (FPR) | 精确率 (Precision) | F1 分数 | 满分类别 | 实测耗时 / 成本 |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **93.0%** | **93.0%** *(132/142)* | **0.0%** *(0/132)* | **100.0%** | **96.4%** | **8 / 11 类 100%** | **35m 49s · ~US$2.44** |

- **底层架构彻底重构升级（告别 RAG，迈向确定性代码智能）**：全面废弃旧版代码分块检索（RAG / ChromaDB / LangChain），重构为**两层确定性代码智能**（Tree-sitter AST + SQLite FTS5 + 调用图 + 按需 LSP + 离线 SAST，可选 Joern CPG / CodeQL）与**六阶段对抗式多智能体引擎**（`Baseline → Architect → Parallel Hunt → Critic → Verifier → Report`），结合 **HardGate 源码词法硬校验**、**Shared Blackboard**、增量检查点**断点续跑**与四格式报告导出。
- **双语 UI 与扩展模型生态**：全量中英文前端 UI 一键切换；支持 20 家主流模型供应商与带 SSRF 防护的自定义 OpenAI 兼容中转站。
- **默认分支切换**：自 `v4.0.0` 起默认分支正式切换为 `master`，下方一键部署命令与文档已全部同步（完整改动见 [v4.0.0 Release Notes](https://github.com/lintsinghua/DeepAudit/releases/tag/v4.0.0)）。

---

## 📸 界面预览

<div align="center">

### 🤖 Agent 审计入口

<img src="docs/assets/README-show/Agent审计入口（首页）.png" alt="Agent审计入口" width="90%">

*首页快速进入 Multi-Agent 深度审计*

</div>

<table>
<tr>
<td width="50%" align="center">
<strong>审计流日志</strong><br/><br/>
<img src="docs/assets/README-show/审计流日志.png" alt="审计流日志" width="95%"><br/>
<em>实时查看 Agent 思考与执行过程</em>
</td>
<td width="50%" align="center">
<strong>智能仪表盘</strong><br/><br/>
<img src="docs/assets/README-show/仪表盘.png" alt="仪表盘" width="95%"><br/>
<em>一眼掌握项目安全态势</em>
</td>
</tr>
<tr>
<td width="50%" align="center">
<strong>即时分析</strong><br/><br/>
<img src="docs/assets/README-show/即时分析.png" alt="即时分析" width="95%"><br/>
<em>粘贴代码 / 上传文件，秒出结果</em>
</td>
<td width="50%" align="center">
<strong>项目管理</strong><br/><br/>
<img src="docs/assets/README-show/项目管理.png" alt="项目管理" width="95%"><br/>
<em>GitHub/GitLab/Gitea 导入，多项目协同管理</em>
</td>
</tr>
</table>

<div align="center">

### 📊 专业报告

<img src="docs/assets/README-show/审计报告示例.png" alt="审计报告" width="90%">

*Agent 审计报告支持 Markdown / JSON / HTML / PDF（图中为逐文件扫描模式，非 Agent 模式报告）*

</div>

---

## 🏆 CVE 漏洞发现

<div align="center">

### **DeepAudit（闭源版本）发现的 55 个漏洞已获得 CVE 编号，其中 6 个影响 OpenClaw 🦞**
### **涉及 17 个知名开源项目**

</div>

#### OpenClaw 🦞 漏洞挖掘成果

DeepAudit 内测版本对 [OpenClaw](https://github.com/openclaw/openclaw) 项目进行了深度安全审计，目前已发现 **6 个安全漏洞**，均已被官方确认并发布安全公告（GHSA）。漏洞类型覆盖命令注入、签名验证绕过、远程代码执行、凭证泄露、资源耗尽及敏感信息泄露，其中包含多个 High 级别漏洞。

| CVE 编号 | GHSA 编号 | 项目 | 项目热度 | 漏洞类型 | CVSS |
|:---|:---|:---|:---:|:---|:----:|
| [CVE-2026-32974](https://nvd.nist.gov/vuln/detail/CVE-2026-32974) | [GHSA-g353-mgv3-8pcj](https://github.com/advisories/GHSA-g353-mgv3-8pcj) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Signature Verification Bypass | 8.6 |
| [CVE-2026-32920](https://nvd.nist.gov/vuln/detail/CVE-2026-32920) | [GHSA-99qw-6mr3-36qr](https://github.com/advisories/GHSA-99qw-6mr3-36qr) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Code Execution | 8.4 |
| [CVE-2026-33575](https://nvd.nist.gov/vuln/detail/CVE-2026-33575) | [GHSA-7h7g-x2px-94hj](https://github.com/advisories/GHSA-7h7g-x2px-94hj) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Credential Exposure | 7.5 |
| [CVE-2026-32917](https://nvd.nist.gov/vuln/detail/CVE-2026-32917) | [GHSA-g2f6-pwvx-r275](https://github.com/openclaw/openclaw/security/advisories/GHSA-g2f6-pwvx-r275) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Command Injection | 9.8 |
| [CVE-2026-32980](https://nvd.nist.gov/vuln/detail/CVE-2026-32980) | [GHSA-jq3f-vjww-8rq7](https://github.com/openclaw/openclaw/security/advisories/GHSA-jq3f-vjww-8rq7) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Resource Exhaustion | 7.5 |
| [CVE-2026-32982](https://nvd.nist.gov/vuln/detail/CVE-2026-32982) | [GHSA-xwcj-hwhf-h378](https://github.com/openclaw/openclaw/security/advisories/GHSA-xwcj-hwhf-h378) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Information Disclosure | 7.5 |

| CVE 编号 | 项目 | 项目热度 | 漏洞类型 | CVSS |
|:---|:---|:---:|:---|:----:|
| [CVE-2026-1884](https://nvd.nist.gov/vuln/detail/cve-2026-1884) | Zentao PMS | [![Stars](https://img.shields.io/github/stars/easysoft/zentaopms?style=social)](https://github.com/easysoft/zentaopms/stargazers) | SSRF | 5.1 |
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
| [CVE-2025-8840](https://nvd.nist.gov/vuln/detail/CVE-2025-8840) | Jsherp | [![Stars](https://img.shields.io/github/stars/jishenghua/jshERP?style=social)](https://github.com/jishenghua/jshERP/stargazers) | Privilege Escalation | 5.4 |
| [CVE-2025-8839](https://nvd.nist.gov/vuln/detail/CVE-2025-8839) | Jsherp | [![Stars](https://img.shields.io/github/stars/jishenghua/jshERP?style=social)](https://github.com/jishenghua/jshERP/stargazers) | Privilege Escalation | 8.8 |
| [CVE-2025-8764](https://nvd.nist.gov/vuln/detail/CVE-2025-8764) | Litemall | [![Stars](https://img.shields.io/github/stars/linlinjava/litemall?style=social)](https://github.com/linlinjava/litemall/stargazers) | XSS | 5.4 |
| [CVE-2025-8753](https://nvd.nist.gov/vuln/detail/CVE-2025-8753) | Litemall | [![Stars](https://img.shields.io/github/stars/linlinjava/litemall?style=social)](https://github.com/linlinjava/litemall/stargazers) | Arbitrary File Deletion | 5.4 |
| [CVE-2025-8708](https://nvd.nist.gov/vuln/detail/CVE-2025-8708) | White-Jotter | [![Stars](https://img.shields.io/github/stars/Antabot/White-Jotter?style=social)](https://github.com/Antabot/White-Jotter/stargazers) | Deserialization | 7.5 |

[查看完整 CVE 列表详情](CVEList.md)

> *以上漏洞由 DeepAudit 团队成员 [@lintsinghua](https://github.com/lintsinghua) [@ez-lbz](https://github.com/ez-lbz) 使用 DeepAudit 挖掘发现。*
>
> 如果您使用 DeepAudit 发现了漏洞，欢迎在 [Issue #135](https://github.com/lintsinghua/DeepAudit/issues/135) 中留言反馈，您的贡献将极大地丰富这份漏洞列表。

---

## 📊 基准评测表现

**OWASP BenchmarkJava v1.2 — 274 个用例（OWASP 得分：93.0% · TPR：93.0% · FPR：0.0% · 精确率：100.0% · F1：96.4% · 8/11 类满分）**

| 用例类别 | CWE | TP | FN | FP | TN | TPR | FPR | 得分 |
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
| **总体（宏平均 / 微平均）** | | **132** | **10** | **0** | **132** | **93.0%** | **0.0%** | **93.0%** |

> **样本与计分。** 从 OWASP BenchmarkJava v1.2 的 2,740 个用例中，用 Hamilton 最大余数法分层抽取 10%（274 例，`seed=42`），其中 142 例预期为阳性、132 例预期为阴性。审计输入剔除了标注答案的 `.xml` 元数据、`expectedresults-1.2.csv` 和 webapp 提示，保留完整 `helpers/` 与 `pom.xml`。类别得分为 `TPR − FPR`，总得分按 11 类等权平均（Macro Youden's J），其余总体指标按用例汇总。[OWASP Benchmark](https://owasp.org/www-project-benchmark/)
>
> **实测配置。** v4.0.0 端到端运行 `standard` 引擎，`max_concurrency=12`，完整启用 Critic 和 Verifier。完成 35/35 个切片、207/207 条 SAST 信号分诊和 313/313 个子智能体。活跃耗时 35m 49s，用量 48.2M tokens，Prompt 缓存命中率 82.8%；通过 OpenRouter 调用 `deepseek/deepseek-v4.1-flash-1017`，本次费用约 US$2.44。

---

## ⚡ 项目概述与核心能力

**DeepAudit v4.0.0** 把静态扫描告警还原到具体的文件、符号和跨文件调用关系。导入仓库或 ZIP 后，平台为审计范围建立确定性索引，按风险分配审查切片，再对每条候选发现独立复核和验证，最终输出保留证据链、修复建议、覆盖率与实际用量的专业报告。

| 核心能力 | v4.0.0 实现方式 | 模式 |
| :--- | :--- | :--- |
| **确定性代码智能** | Tree-sitter AST、SQLite FTS5、调用图与按需 LSP 导航，可选 Joern CPG 或 CodeQL 补充跨文件污点数据流 | Agent |
| **六阶段对抗式 Multi-Agent + HardGate** | HardGate 逐项核对源码引文，Critic 与 Verifier 独立复核与验证，Shared Blackboard 持久化候选与裁决 | Agent |
| **全仓聚合深扫与细粒度检查点** | 按风险合并相关文件审查，支持目标文件与排除模式，切片与复核状态落盘支持自动重试或一键断点续跑 | Agent |
| **四格式专业报告导出** | 输出含证据链、最小修复 diff、切片覆盖率与用量的 Markdown / JSON / HTML / PDF 报告 | Agent |
| **项目管理** | 支持 GitHub / GitLab / Gitea 导入与 ZIP 上传，多项目协同管理，覆盖 10+ 编程语言 | 通用 |
| **即时分析与逐文件扫描** | 代码片段秒级分析（粘贴即用），并支持少量文件 / 小型代码库的逐文件扫描 | 通用 |
| **五维检测与 What-Why-How** | 覆盖 Bug / 安全 / 性能 / 风格 / 可维护性，提供精准定位、根因解释与修复建议 | 通用 |
| **审计规则与提示词模板** | 内置 OWASP Top 10:2025（默认，保留 2021 兼容集）与自定义规则集，可视化管理中英文双语提示词模板 | 通用 |
| **运行时配置与双语 UI** | 浏览器内配置 20+ 模型供应商、自定义中转站与内网 Ollama，无需重启服务；原生中英文界面切换 | 通用 |

---

## 🏗️ 系统架构

### 整体架构图

<div align="center">
<img src="docs/assets/README-show/架构图.png" alt="DeepAudit v4.0.0 架构图" width="90%">
</div>

### 🔄 审计工作流

| 阶段 | 输入、处理与输出 |
| :--- | :--- |
| 1. **Baseline** | CodeIndex 用 Tree-sitter 和 SQLite FTS5 建立 AST、符号索引与调用图。Docker 沙箱按语言和可用工具运行离线 SAST（Semgrep、Bandit、Gitleaks、OSV-Scanner、Gosec、Cppcheck、PHPStan），可选 Joern CPG 或 CodeQL。 |
| 2. **Architect** | 识别外部入口与鉴权、校验等防御机制，记录项目污点规范，提出优先审查的跨文件调用链切片。 |
| 3. **Parallel Hunt** | 按风险聚合切片，将范围内 100% 已识别的安全相关文件和 SAST 信号纳入计划。Hunter 并行使用 `submit_candidate_finding` 和 `complete_slice` 提交证据与分诊结果，经 HardGate 校验，并用自定义规则扩查变体。 |
| 4. **Critic** | 使用独立上下文复核候选，排除误报并校准严重性。同一文件的候选按顺序审查，避免并发复核时互判为重复项。 |
| 5. **Verifier** | 独立运行相关的沙箱回归测试（Tier B），或核对可跨文件追溯的静态证据链（Tier C）。确认时给出修复指南与最小修复 diff。 |
| 6. **Report** | 汇总安全评分、切片覆盖率和费用，导出 Markdown / JSON / HTML（转义不可信内容） / PDF（WeasyPrint 渲染）。 |

### 🛡️ 支持的漏洞类型

<table>
<tr>
<td>

| 漏洞类型 | 描述 |
|---------|------|
| `sql_injection` | SQL 注入 |
| `xss` | 跨站脚本攻击 |
| `command_injection` | 命令注入 |
| `path_traversal` | 路径遍历 |
| `ssrf` | 服务端请求伪造 |
| `xxe` | XML 外部实体注入 |

</td>
<td>

| 漏洞类型 | 描述 |
|---------|------|
| `insecure_deserialization` | 不安全反序列化 |
| `hardcoded_secret` | 硬编码密钥 |
| `weak_crypto` | 弱加密算法 |
| `authentication_bypass` | 认证绕过 |
| `authorization_bypass` | 授权绕过 |
| `idor` | 不安全直接对象引用 |

</td>
</tr>
</table>

### 📂 项目代码结构

```text
DeepAudit/
├── backend/app/services/
│   ├── audit_engine/
│   │   ├── agents/                  # 角色分工与切片
│   │   ├── blackboard/              # 共享黑板与 HardGate 证据校验
│   │   ├── intelligence/            # 代码索引、LSP 与 Layer B
│   │   ├── runtime/                 # 模型调用、工具协议与事件
│   │   ├── sandbox/                 # 任务容器与镜像路由
│   │   ├── sast/                    # 离线扫描与信号归一化
│   │   └── tools/                   # 按角色提供的审计工具
│   └── llm/                         # 20+ 模型适配、路由与缓存
├── frontend/src/pages/AgentAudit/   # V3 终端工作台
├── docker/sandbox/                  # 模块化沙箱镜像
└── docs/                            # 用户、开发与运维文档
```

延伸文档：[系统架构与文档索引](docs/ARCHITECTURE.md) · [引擎实现](docs/AGENT_AUDIT_ARCHITECTURE.md) · [Agent 审计指南](docs/AGENT_AUDIT.md)

---

## 🔌 支持的 LLM 平台

<table>
<tr>
<td align="center" valign="top" width="33%">
<strong>国际与聚合平台</strong>
<p>
OpenAI · Anthropic Claude · Google Gemini<br/>
xAI · Mistral AI · Azure OpenAI<br/>
OpenRouter（多模型聚合与 Auto Router）<br/>
SiliconFlow · Groq · Together AI · Fireworks AI
</p>
</td>
<td align="center" valign="top" width="33%">
<strong>国内平台</strong>
<p>
DeepSeek（V4-Pro / V4.1-Flash）<br/>
通义千问（Qwen4-Max / Qwen3.8）<br/>
智谱 GLM（GLM-5.4 / GLM-5.3）<br/>
Moonshot Kimi · 文心一言 · MiniMax · 豆包
</p>
</td>
<td align="center" valign="top" width="33%">
<strong>本地部署与自定义中转站</strong>
<p>
<strong>Ollama</strong>（DeepSeek / Qwen / GLM / Llama）<br/>
<em>使用内网模型时，源码留在内网</em><br/>
<strong>OpenAI 兼容中转站</strong><br/>
<em>默认支持公网 HTTPS，内置 DNS/IP 防 SSRF 校验</em>
</p>
</td>
</tr>
</table>

OpenRouter 与主流旗舰端点支持原生推理强度与 Prompt 缓存（实测缓存命中率 80%–92%，Java 基准为 82.8%）。模型 ID 以所选端点为准，详见 [平台与配置](docs/LLM_PROVIDERS.md)。

---

## 🚀 快速开始

### 方式一：一行命令部署（推荐）

使用预构建 Docker 镜像，无需克隆代码。首次启动前请在运行 Compose 的 shell 中导出以下环境变量：

- `BOOTSTRAP_ADMIN_EMAIL` 与 `BOOTSTRAP_ADMIN_PASSWORD`：未注册邮箱及 12–72 UTF-8 字节的专用密码；升级旧演示账户见 [管理员初始化说明](docs/DEPLOYMENT.md#初始化管理员)。
- `SECRET_KEY`：用 `openssl rand -hex 32` 生成并妥善保存，每次启动保持一致；升级前请参阅 [签名密钥配置](docs/DEPLOYMENT.md#配置签名密钥)。
- `LLM_PROVIDER`、`LLM_MODEL` 与 `LLM_API_KEY`（可选，也可登录后在浏览器系统配置中填写）。完整离线扫描需在后端 Docker 主机准备 [模块化沙箱镜像](docs/DEPLOYMENT.md#模块化沙箱镜像)。

```bash
# 海外 / 标准版（GHCR）
curl -fsSL https://raw.githubusercontent.com/lintsinghua/DeepAudit/master/docker-compose.prod.yml | docker compose -f - up -d

# 国内加速版（南京大学 GHCR 镜像站：ghcr.nju.edu.cn，作者亲测非常快）
curl -fsSL https://raw.githubusercontent.com/lintsinghua/DeepAudit/master/docker-compose.prod.cn.yml | docker compose -f - up -d
```

<details>
<summary>国内镜像站详情、手动拉取镜像与 Docker 加速配置（点击展开）</summary>

国内镜像源由 [南京大学开源镜像站](https://mirrors.nju.edu.cn/) 提供支持。如需单独手动拉取镜像：

```bash
docker pull ghcr.nju.edu.cn/lintsinghua/deepaudit-frontend:latest
docker pull ghcr.nju.edu.cn/lintsinghua/deepaudit-backend:latest
docker pull ghcr.nju.edu.cn/lintsinghua/deepaudit-sandbox:latest
```

如果拉取基础镜像仍较慢，可在 Docker 配置（Linux/macOS 为 `/etc/docker/daemon.json`，Windows 为 Docker Desktop → Settings → Docker Engine）中添加镜像加速器：

```json
{
  "registry-mirrors": [
    "https://docker.1ms.run",
    "https://dockerproxy.com",
    "https://hub.rat.dev"
  ]
}
```

保存后重启 Docker（Linux 执行 `sudo systemctl restart docker`，macOS / Windows 重启 Docker Desktop）。

</details>

> 启动成功后访问 **http://localhost:3000** 开始体验。

### 方式二：克隆代码部署

适合需要自定义配置或二次开发的用户：

```bash
# 1. 克隆项目
git clone --branch master https://github.com/lintsinghua/DeepAudit.git && cd DeepAudit

# 2. 初始化配置文件（必填 SECRET_KEY、BOOTSTRAP_ADMIN_EMAIL、BOOTSTRAP_ADMIN_PASSWORD）
cp backend/env.example backend/.env
# 生成并写入随机 32 字节 SECRET_KEY（也可用 openssl rand -hex 32 手动填入）
sed -i.bak "s|^SECRET_KEY=$|SECRET_KEY=$(openssl rand -hex 32)|" backend/.env && rm -f backend/.env.bak
# 编辑 backend/.env，填写 BOOTSTRAP_ADMIN_EMAIL、BOOTSTRAP_ADMIN_PASSWORD（12-72 字节）及可选的 LLM API Key

# 3. 启动服务（首次启动会自动构建沙箱镜像，前端会在后端健康检查通过后启动）
docker compose up -d

# 4. 确认后端已健康运行（若启动失败，查看缺失配置或报错原因）
docker compose ps
docker compose logs --tail=50 backend
```

### 方式三：本地源码开发

环境要求：**Python 3.11+**、**Node.js 20+**、**PostgreSQL 15+**、**Docker**（用于沙箱）。

```bash
# 1. 启动基础设施服务
docker compose up -d redis db adminer

# 2. 启动后端
cd backend
cp env.example .env   # 填写 SECRET_KEY 与 BOOTSTRAP_ADMIN_*
uv sync && source .venv/bin/activate
alembic upgrade head
uvicorn app.main:app --reload

# 3. 启动前端（另开终端）
cd frontend
cp .env.example .env
pnpm install && pnpm dev

# 4. 构建基础沙箱镜像（在仓库根目录执行，Java/Go/C++ 等语言扩展可按需添加）
bash docker/sandbox/build.sh base
```

---

## 🦖 发展路线图

- [x] 确定性索引、离线 SAST 与可选 Layer B（Joern / CodeQL）
- [x] 六阶段对抗式审计、HardGate 与共享黑板
- [x] 全仓聚合深扫、检查点续跑、V3 工作台与四格式报告
- [x] 全量中英文前端 UI 与 20+ 模型供应商 / 安全中转站适配
- [ ] PR 增量审计与 CI 集成
- [ ] 生成带最小修复的 Auto-Fix PR
- [ ] 覆盖多语言的完整基准评测套件
- [ ] MCP 工具集成

---

## 🤝 贡献与社区

非常欢迎各种形式的贡献（Issue、PR、文档完善），详情请参阅 [CONTRIBUTING.md](./CONTRIBUTING.md)。

### 📬 联系作者

<div align="center">

**欢迎交流探讨技术问题、功能建议；平台定制、代码审计服务、技术咨询与合作洽谈请通过邮箱联系。**

| 联系方式 | 详情 |
|:---:|:---:|
| **邮箱** | **lintsinghua@qq.com** |
| **GitHub** | [@lintsinghua](https://github.com/lintsinghua) |

</div>

## 📈 项目热度

<a href="https://star-history.com/#lintsinghua/DeepAudit&Date">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="docs/images/star-history-dark.svg" />
   <source media="(prefers-color-scheme: light)" srcset="docs/images/star-history-light.svg" />
   <img alt="Star History Chart" src="docs/images/star-history-light.svg" />
 </picture>
</a>

## 📄 许可证

本项目采用 [AGPL-3.0 License](LICENSE) 开源。

## 致谢

- **后端与模型** — [FastAPI](https://fastapi.tiangolo.com/), [LiteLLM](https://litellm.ai/)
- **代码分析** — [Tree-sitter](https://tree-sitter.github.io/tree-sitter/), [Semgrep](https://semgrep.dev/), [Bandit](https://bandit.readthedocs.io/), [Gitleaks](https://github.com/gitleaks/gitleaks), [OSV-Scanner](https://google.github.io/osv-scanner/), [ast-grep](https://ast-grep.github.io/), [Joern](https://joern.io/), [CodeQL](https://codeql.github.com/)
- **报告与前端** — [WeasyPrint](https://weasyprint.org/), [React](https://react.dev/), [Vite](https://vite.dev/), [Radix UI](https://www.radix-ui.com/), [TailwindCSS](https://tailwindcss.com/), [shadcn/ui](https://ui.shadcn.com/)

---

## ⚠️ 安全声明、隐私与免责条款

- **合法授权使用**：本项目仅供网络空间安全学术研究、教学学习及经合法授权的安全评估使用，严禁任何未经授权的漏洞测试、渗透测试或非法用途。
- **代码隐私与合规**：使用云端 LLM 服务商或中转站时，待审计代码片段将发送至所配置的模型端点；处理敏感或内部代码请使用本地模型（如 Ollama），并严格遵守数据保护与隐私法规。
- **漏洞上报责任**：发现任何安全漏洞请通过合法渠道负责任地上报，严禁利用漏洞从事非法活动。
- **免责声明**：使用者需对自身行为承担全部法律责任，作者不对任何因使用本项目产生的直接或间接损失负责。完整政策请参阅 [DISCLAIMER.md](DISCLAIMER.md) 与 [SECURITY.md](SECURITY.md)。

---

<div align="center">
  <strong>Made by <a href="https://github.com/lintsinghua">lintsinghua</a></strong>
</div>
