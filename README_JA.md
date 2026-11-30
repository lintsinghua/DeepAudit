# DeepAudit - 誰もが持てる AI 監査チーム、脆弱性発見を身近に 🦸‍♂️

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
  <a href="README.md">简体中文</a> | <a href="README_EN.md">English</a> | <strong>日本語</strong>
</p>

</div>

<div align="center">
  <img src="docs/assets/DeepAudit.gif" alt="DeepAudit Demo" width="90%">
</div>

---

## 📰 News

> [!IMPORTANT]
> **🚀 2026-11-30｜[DeepAudit v4.0.0 正式リリース](https://github.com/lintsinghua/DeepAudit/releases/tag/v4.0.0) — 基盤アーキテクチャを全面刷新、OWASP BenchmarkJava v1.2 スコア 93.0%（誤検知率 0.0%）**

| OWASP 総合スコア | 再現率 (TPR) | 偽陽性率 (FPR) | 適合率 (Precision) | F1 スコア | 満点 CWE カテゴリ | 実稼働時間 / 費用 |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **93.0%** | **93.0%** *(132/142)* | **0.0%** *(0/132)* | **100.0%** | **96.4%** | **8 / 11 カテゴリ 100%** | **35m 49s · ~US$2.44** |

- **🔥 基盤アーキテクチャの全面刷新（RAG から決定論的コード解析へ）**：従来のチャンク分割 RAG / ChromaDB / LangChain パイプラインを全面廃止し、**2 層の決定論的コード解析**（Tree-sitter AST・SQLite FTS5・コールグラフ・オンデマンド LSP・オフライン SAST、オプションで Joern CPG / CodeQL）と**6 段階の対抗型マルチエージェントエンジン**（`Baseline → Architect → Parallel Hunt → Critic → Verifier → Report`）へ一新。**HardGate ソース検証**、**Shared Blackboard**、リポジトリ全体の深層スキャン、V3 ターミナルワークベンチ、増分チェックポイントからのワンクリック再開、4 形式レポート出力を統合しました。
- **📊 客観的な実測成果（高精度・誤検知ゼロ・低コスト）**：正解手がかりを除去した厳密層化抽出 274 件の [OWASP BenchmarkJava v1.2](#-ベンチマーク評価) を Critic・Verifier 込みでエンドツーエンド計測し、**OWASP スコア 93.0%・TPR 93.0%・FPR 0.0%・Precision 100.0%・F1 96.4%**、11 カテゴリ中 **8 カテゴリで 100.0%** を達成。35/35 スライス・207/207 シグナル・313/313 サブエージェントを完走し、プロンプトキャッシュヒット率 **82.8%**、実測コストは約 **US$2.44** でした。
- **🔀 既定ブランチの変更**：`v4.0.0` より既定ブランチを `master` に移行し、すべてのデプロイ手順を更新しました（詳細は [v4.0.0 Release Notes](https://github.com/lintsinghua/DeepAudit/releases/tag/v4.0.0) を参照）。

---

## 📸 画面プレビュー

<div align="center">

### 🤖 Agent 監査エントリー

<img src="docs/assets/README-show/Agent审计入口（首页）.png" alt="Agent監査エントリー" width="90%">

*ホームページから Multi-Agent ディープ監査へすばやくアクセス*

</div>

<table>
<tr>
<td width="50%" align="center">
<strong>📋 監査フローログ</strong><br/><br/>
<img src="docs/assets/README-show/审计流日志.png" alt="監査フローログ" width="95%"><br/>
<em>Agent の思考と実行プロセスをリアルタイムで確認</em>
</td>
<td width="50%" align="center">
<strong>🎛️ スマートダッシュボード</strong><br/><br/>
<img src="docs/assets/README-show/仪表盘.png" alt="ダッシュボード" width="95%"><br/>
<em>プロジェクトのセキュリティ状況を一目で把握</em>
</td>
</tr>
<tr>
<td width="50%" align="center">
<strong>⚡ 即時分析</strong><br/><br/>
<img src="docs/assets/README-show/即时分析.png" alt="即時分析" width="95%"><br/>
<em>コード貼り付け / ファイルアップロードで、数秒で結果が出る</em>
</td>
<td width="50%" align="center">
<strong>🗂️ プロジェクト管理</strong><br/><br/>
<img src="docs/assets/README-show/项目管理.png" alt="プロジェクト管理" width="95%"><br/>
<em>GitHub/GitLab/Gitea からのインポート、複数プロジェクトの協調管理</em>
</td>
</tr>
</table>

<div align="center">

### 📊 プロフェッショナルレポート

<img src="docs/assets/README-show/审计报告示例.png" alt="監査レポート" width="90%">

*Agent 監査レポートの出力形式は Markdown / JSON / HTML / PDF*（図はクイックモードであり、Agent モードのレポートではありません）

</div>

---

## 🏆 CVE 脆弱性の発見実績

<div align="center">

### **DeepAudit（クローズドソース版）はすでに 49 件の CVE 番号 と 6 件の GHSA セキュリティアドバイザリを獲得🦞**
### **17 の著名なオープンソースプロジェクトが対象**
</div>

#### OpenClaw🦞 脆弱性発掘の成果

DeepAudit の内部テスト版は [OpenClaw](https://github.com/openclaw/openclaw) プロジェクトに対して深度セキュリティ監査を実施し、現時点で **6 件のセキュリティ脆弱性** を発見しました。いずれも公式に確認され、セキュリティアドバイザリ（GHSA）が公開されています。脆弱性の種類はコマンドインジェクション、署名検証バイパス、リモートコード実行、認証情報漏洩、リソース枯渇、機密情報漏洩をカバーし、その中には複数の High レベルの脆弱性が含まれています。さらなる脆弱性の発掘も継続中です。

| GHSA 番号 | プロジェクト | 人気度 | 脆弱性タイプ | 深刻度 |
|:---|:---|:---:|:---|:----:|
| [GHSA-g353-mgv3-8pcj](https://github.com/advisories/GHSA-g353-mgv3-8pcj) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Signature Verification Bypass | 8.6 |
| [GHSA-99qw-6mr3-36qr](https://github.com/advisories/GHSA-99qw-6mr3-36qr) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Code Execution | 8.5 |
| [GHSA-7h7g-x2px-94hj](https://github.com/advisories/GHSA-7h7g-x2px-94hj) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Credential Exposure | 6.9 |
| [GHSA-g2f6-pwvx-r275](https://github.com/openclaw/openclaw/security/advisories/GHSA-g2f6-pwvx-r275) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Command Injection | Medium |
| [GHSA-jq3f-vjww-8rq7](https://github.com/openclaw/openclaw/security/advisories/GHSA-jq3f-vjww-8rq7) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Resource Exhaustion | High |
| [GHSA-xwcj-hwhf-h378](https://github.com/openclaw/openclaw/security/advisories/GHSA-xwcj-hwhf-h378) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Information Disclosure | Medium |

| CVE 番号 | プロジェクト | 人気度 | 脆弱性タイプ | CVSS |
|:---|:---|:---:|:---|:----:|
| [CVE-2026-1884](https://nvd.nist.gov/vuln/detail/cve-2026-1884) | Zentao PMS | [![Stars](https://img.shields.io/github/stars/easysoft/zentaopms?style=social)](https://github.com/easysoft/zentaopms/stargazers) | SSRF | 5.1  |
| [CVE-2025-13789](https://nvd.nist.gov/vuln/detail/CVE-2025-13789) | Zentao PMS | [![Stars](https://img.shields.io/github/stars/easysoft/zentaopms?style=social)](https://github.com/easysoft/zentaopms/stargazers) | SSRF | 5.3  |
| [CVE-2025-13787](https://nvd.nist.gov/vuln/detail/CVE-2025-13787) | Zentao PMS | [![Stars](https://img.shields.io/github/stars/easysoft/zentaopms?style=social)](https://github.com/easysoft/zentaopms/stargazers) | Privilege Escalation | 9.1  |
| [CVE-2025-64428](https://nvd.nist.gov/vuln/detail/CVE-2025-64428) | Dataease | [![Stars](https://img.shields.io/github/stars/dataease/dataease?style=social)](https://github.com/dataease/dataease/stargazers) | JNDI Injection | 9.8  |
| [CVE-2025-13246](https://nvd.nist.gov/vuln/detail/CVE-2025-13246) | Modulithshop | [![Stars](https://img.shields.io/github/stars/shsuishang/modulithshop?style=social)](https://github.com/shsuishang/modulithshop/stargazers) | SQL Injection | 6.3  |
| [CVE-2025-64163](https://nvd.nist.gov/vuln/detail/CVE-2025-64163) | Dataease | [![Stars](https://img.shields.io/github/stars/dataease/dataease?style=social)](https://github.com/dataease/dataease/stargazers) | SSRF | 9.8  |
| [CVE-2025-64164](https://nvd.nist.gov/vuln/detail/CVE-2025-64164) | Dataease | [![Stars](https://img.shields.io/github/stars/dataease/dataease?style=social)](https://github.com/dataease/dataease/stargazers) | JNDI Injection | 9.8  |
| [CVE-2025-11581](https://nvd.nist.gov/vuln/detail/CVE-2025-11581) | PowerJob | [![Stars](https://img.shields.io/github/stars/PowerJob/PowerJob?style=social)](https://github.com/PowerJob/PowerJob/stargazers) | Privilege Escalation | 7.5  |
| [CVE-2025-11580](https://nvd.nist.gov/vuln/detail/CVE-2025-11580) | PowerJob | [![Stars](https://img.shields.io/github/stars/PowerJob/PowerJob?style=social)](https://github.com/PowerJob/PowerJob/stargazers) | Privilege Escalation | 5.3  |
| [CVE-2025-10771](https://nvd.nist.gov/vuln/detail/CVE-2025-10771) | Jimureport | [![Stars](https://img.shields.io/github/stars/jeecgboot/JimuReport?style=social)](https://github.com/jeecgboot/JimuReport/stargazers) | Deserialization | 9.8  |
| [CVE-2025-10770](https://nvd.nist.gov/vuln/detail/CVE-2025-10770) | Jimureport | [![Stars](https://img.shields.io/github/stars/jeecgboot/JimuReport?style=social)](https://github.com/jeecgboot/JimuReport/stargazers) | Deserialization | 6.5  |
| [CVE-2025-10769](https://nvd.nist.gov/vuln/detail/CVE-2025-10769) | H2o-3 | [![Stars](https://img.shields.io/github/stars/h2oai/h2o-3?style=social)](https://github.com/h2oai/h2o-3/stargazers) | Deserialization | 9.8  |
| [CVE-2025-10768](https://nvd.nist.gov/vuln/detail/CVE-2025-10768) | H2o-3 | [![Stars](https://img.shields.io/github/stars/h2oai/h2o-3?style=social)](https://github.com/h2oai/h2o-3/stargazers) | Deserialization | 9.8  |
| [CVE-2025-58045](https://nvd.nist.gov/vuln/detail/CVE-2025-58045) | Dataease | [![Stars](https://img.shields.io/github/stars/dataease/dataease?style=social)](https://github.com/dataease/dataease/stargazers) | JNDI Injection | 9.8  |
| [CVE-2025-10423](https://nvd.nist.gov/vuln/detail/CVE-2025-10423) | Newbee-mall | [![Stars](https://img.shields.io/github/stars/newbee-ltd/newbee-mall?style=social)](https://github.com/newbee-ltd/newbee-mall/stargazers) | Guessable Captcha | 3.7  |
| [CVE-2025-10422](https://nvd.nist.gov/vuln/detail/CVE-2025-10422) | Newbee-mall | [![Stars](https://img.shields.io/github/stars/newbee-ltd/newbee-mall?style=social)](https://github.com/newbee-ltd/newbee-mall/stargazers) | Privilege Escalation | 4.3  |
| [CVE-2025-9835](https://nvd.nist.gov/vuln/detail/CVE-2025-9835) | Mall | [![Stars](https://img.shields.io/github/stars/macrozheng/mall?style=social)](https://github.com/macrozheng/mall/stargazers) | Privilege Escalation | 4.3  |
| [CVE-2025-9737](https://nvd.nist.gov/vuln/detail/CVE-2025-9737) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9736](https://nvd.nist.gov/vuln/detail/CVE-2025-9736) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9735](https://nvd.nist.gov/vuln/detail/CVE-2025-9735) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9734](https://nvd.nist.gov/vuln/detail/CVE-2025-9734) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9719](https://nvd.nist.gov/vuln/detail/CVE-2025-9719) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9718](https://nvd.nist.gov/vuln/detail/CVE-2025-9718) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9717](https://nvd.nist.gov/vuln/detail/CVE-2025-9717) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9716](https://nvd.nist.gov/vuln/detail/CVE-2025-9716) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9715](https://nvd.nist.gov/vuln/detail/CVE-2025-9715) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9683](https://nvd.nist.gov/vuln/detail/CVE-2025-9683) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9682](https://nvd.nist.gov/vuln/detail/CVE-2025-9682) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9681](https://nvd.nist.gov/vuln/detail/CVE-2025-9681) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9680](https://nvd.nist.gov/vuln/detail/CVE-2025-9680) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9659](https://nvd.nist.gov/vuln/detail/CVE-2025-9659) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9658](https://nvd.nist.gov/vuln/detail/CVE-2025-9658) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9657](https://nvd.nist.gov/vuln/detail/CVE-2025-9657) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9655](https://nvd.nist.gov/vuln/detail/CVE-2025-9655) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9646](https://nvd.nist.gov/vuln/detail/CVE-2025-9646) | O2oa | [![Stars](https://img.shields.io/github/stars/o2oa/o2oa?style=social)](https://github.com/o2oa/o2oa/stargazers) | XSS | 5.4  |
| [CVE-2025-9602](https://nvd.nist.gov/vuln/detail/CVE-2025-9602) | RockOA | [![Stars](https://img.shields.io/github/stars/rainrocka/xinhu?style=social)](https://github.com/rainrocka/xinhu/stargazers) | Database Backdoor | 6.5  |
| [CVE-2025-9514](https://nvd.nist.gov/vuln/detail/CVE-2025-9514) | Mall | [![Stars](https://img.shields.io/github/stars/macrozheng/mall?style=social)](https://github.com/macrozheng/mall/stargazers) | Privilege Escalation | 3.7  |
| [CVE-2025-9264](https://nvd.nist.gov/vuln/detail/CVE-2025-9264) | Xxl-job | [![Stars](https://img.shields.io/github/stars/xuxueli/xxl-job?style=social)](https://github.com/xuxueli/xxl-job/stargazers) | Privilege Escalation | 5.4  |
| [CVE-2025-9263](https://nvd.nist.gov/vuln/detail/CVE-2025-9263) | Xxl-job | [![Stars](https://img.shields.io/github/stars/xuxueli/xxl-job?style=social)](https://github.com/xuxueli/xxl-job/stargazers) | Privilege Escalation | 4.3  |
| [CVE-2025-9241](https://nvd.nist.gov/vuln/detail/CVE-2025-9241) | Eladmin | [![Stars](https://img.shields.io/github/stars/elunez/eladmin?style=social)](https://github.com/elunez/eladmin/stargazers) | CSV/XLSX Injection | 7.5  |
| [CVE-2025-9240](https://nvd.nist.gov/vuln/detail/CVE-2025-9240) | Eladmin | [![Stars](https://img.shields.io/github/stars/elunez/eladmin?style=social)](https://github.com/elunez/eladmin/stargazers) | Sensitive Information Disclosure | 4.3  |
| [CVE-2025-9239](https://nvd.nist.gov/vuln/detail/CVE-2025-9239) | Eladmin | [![Stars](https://img.shields.io/github/stars/elunez/eladmin?style=social)](https://github.com/elunez/eladmin/stargazers) | Hardcoded Credentials | 3.7  |
| [CVE-2025-8974](https://nvd.nist.gov/vuln/detail/CVE-2025-8974) | Litemall | [![Stars](https://img.shields.io/github/stars/linlinjava/litemall?style=social)](https://github.com/linlinjava/litemall/stargazers) | Hardcoded Credentials | 9.8  |
| [CVE-2025-8852](https://nvd.nist.gov/vuln/detail/CVE-2025-8852) | Wukong CRM | [![Stars](https://img.shields.io/github/stars/WuKongOpenSource/WukongCRM-11.0-JAVA?style=social)](https://github.com/WuKongOpenSource/WukongCRM-11.0-JAVA/stargazers) | Sensitive Information Disclosure | 4.3  |
| [CVE-2025-8840](https://nvd.nist.gov/vuln/detail/CVE-2025-8840) | Jsherp | [![Stars](https://img.shields.io/github/stars/jishenghua/jshERP?style=social)](https://github.com/jishenghua/jshERP/stargazers) | Privilege Escalation | 5.4  |
| [CVE-2025-8839](https://nvd.nist.gov/vuln/detail/CVE-2025-8839) | Jsherp | [![Stars](https://img.shields.io/github/stars/jishenghua/jshERP?style=social)](https://github.com/jishenghua/jshERP/stargazers) | Privilege Escalation | 8.8  |
| [CVE-2025-8764](https://nvd.nist.gov/vuln/detail/CVE-2025-8764) | Litemall | [![Stars](https://img.shields.io/github/stars/linlinjava/litemall?style=social)](https://github.com/linlinjava/litemall/stargazers) | XSS | 5.4  |
| [CVE-2025-8753](https://nvd.nist.gov/vuln/detail/CVE-2025-8753) | Litemall | [![Stars](https://img.shields.io/github/stars/linlinjava/litemall?style=social)](https://github.com/linlinjava/litemall/stargazers) | Arbitrary File Deletion | 5.4  |
| [CVE-2025-8708](https://nvd.nist.gov/vuln/detail/CVE-2025-8708) | White-Jotter | [![Stars](https://img.shields.io/github/stars/Antabot/White-Jotter?style=social)](https://github.com/Antabot/White-Jotter/stargazers) | Deserialization | 7.5  |

👉 [完全な CVE リストの詳細を見る](CVEList.md)

> *上記の脆弱性は、DeepAudit チームメンバー [@lintsinghua](https://github.com/lintsinghua) [@ez-lbz](https://github.com/ez-lbz) が DeepAudit を使用して発見したものです*

> DeepAudit を使って脆弱性を発見された場合は、ぜひ [Issues](https://github.com/lintsinghua/DeepAudit/issues/135) にてフィードバックをお寄せください。皆さまの貢献がこの脆弱性リストを大いに充実させます。誠にありがとうございます！

---

## 📊 ベンチマーク評価

**OWASP BenchmarkJava v1.2 — 274 件**

| 指標 | 結果 | 算出方法 |
| :--- | ---: | :--- |
| OWASP Benchmark スコア | **93.0%** | 各カテゴリを等しく重み付け（Macro Youden’s J） |
| 真陽性率（TPR / 再現率） | **93.0%** | 132 / 142 |
| 偽陽性率（FPR） | **0.0%** | 0 / 132 |
| 適合率（Precision） | **100.0%** | 132 / 132 |
| F1 スコア | **96.4%** | 全用例をまとめて集計 |
| 満点のカテゴリ | **8 / 11** | スコアが 100.0% の CWE カテゴリ |

| カテゴリ | CWE | TP | FN | FP | TN | TPR | FPR | スコア |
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
| **全体（マクロ / マイクロ）** |  | **132** | **10** | **0** | **132** | **93.0%** | **0.0%** | **93.0%** |

> **標本と採点方法。** OWASP BenchmarkJava v1.2 の 2,740 件から Hamilton の最大剰余法で 10% を層化抽出しました（274 件、`seed=42`、正解ラベルで陽性 142 件、陰性 132 件）。監査入力から正解メタデータの `.xml`、`expectedresults-1.2.csv`、webapp のヒントを除き、`helpers/` の全内容と `pom.xml` は保持しました。各カテゴリのスコアは TPR − FPR です。総合スコアは 11 カテゴリの単純平均、それ以外の全体指標は用例をまとめた集計です。[OWASP Benchmark](https://owasp.org/www-project-benchmark/)
>
> **実行条件。** v4.0.0 の `standard` エンジンを `max_concurrency=12`、Critic と Verifier の両方を有効にして最後まで実行しました。スライス 35/35 件、SAST シグナルの判定 207/207 件、サブエージェント 313/313 件が完了しました。実稼働時間は 35 分 49 秒（35m 49s）、利用量は 48.2M トークン、プロンプトキャッシュのヒット率は 82.8% でした。OpenRouter 経由で `deepseek/deepseek-v4.1-flash-1017` を利用し、費用は約 US$2.44 でした。

---

## ⚡ プロジェクト概要

**DeepAudit v4.0.0** は、静的解析の警告を、その根拠となるファイル、シンボル、呼び出し関係に結び付けます。リポジトリまたは ZIP を取り込むと、監査範囲を索引化し、レビュー単位（スライス）を割り当てます。各候補を独立にレビュー、検証し、証拠の連鎖、修正案、カバレッジ、利用量をレポートにまとめます。

## 💡 なぜ DeepAudit を選ぶのか？

<div align="center">

| 監査で確認したいこと | v4.0.0 の仕組み |
| :--- | :--- |
| ファイルをまたぐ呼び出しを追うには？ | **決定論的コード解析（Layer A + Layer B）**。索引からシンボル、呼び出し元、参照を特定し、必要に応じて Joern または CodeQL でデータフローを補います。 |
| モデルの判断を確かめるには？ | **6 段階の対抗型監査**。HardGate が引用をソースと照合し、Critic と Verifier が個別に評価します。共有ブラックボードには候補、証拠、判定が残ります。 |
| 大きなリポジトリの監査が中断したら？ | **全体スキャンと細粒度チェックポイント**。関連ファイルを同じスライスにまとめ、再開時は完了したスライスとレビューを引き継ぎます。 |
| コードの送信先と費用を管理するには？ | **ローカル運用、モデルルーティング、プロンプトキャッシュ**。社内の Ollama またはクラウドを選択でき、タスク単位でキャッシュ利用量と推定費用を確認できます。 |

</div>

---

## 🏗️ システムアーキテクチャ

### 全体アーキテクチャ図

<div align="center">
<img src="docs/assets/README-show/架构图.png" alt="DeepAudit v4.0.0 アーキテクチャ図" width="90%">
</div>

### 🔄 監査ワークフロー

| 段階 | 処理と成果物 |
| :--- | :--- |
| 1. **Baseline** | CodeIndex が Tree-sitter の AST 索引、SQLite FTS5 の検索索引、コールグラフを構築します。Docker サンドボックスでは言語と導入状況に応じてオフライン SAST（Semgrep、Bandit、Gitleaks、OSV-Scanner、Gosec、Cppcheck、PHPStan）を実行し、必要に応じて Joern CPG または CodeQL を併用します。 |
| 2. **Architect** | 外部入力の入口と認可・検証などの防御機構を特定し、プロジェクト固有の汚染追跡仕様と、優先してたどる呼び出し経路のスライスを記録します。 |
| 3. **Parallel Hunt** | リスクに応じてスライスをまとめ、範囲内で特定したセキュリティ関連ファイルと SAST シグナルの 100% を計画に含めます。並列の Hunter が `submit_candidate_finding` と `complete_slice` で証拠と判定を登録し、HardGate で照合します。カスタムルールで類似箇所も調べます。 |
| 4. **Critic** | 独立したコンテキストで候補をレビューし、誤検知を除いて重大度を調整します。同一ファイル内の候補は順番に扱い、互いを重複として棄却する競合を防ぎます。 |
| 5. **Verifier** | 関連する回帰テストをサンドボックスで実行するか（Tier B）、必要に応じてファイル間の静的な証拠の連鎖をたどります（Tier C）。確認済みの指摘には修正手順と最小差分を添えます。 |
| 6. **Report** | セキュリティスコア、スライスのカバレッジ、費用を集計します。Markdown / JSON / HTML / PDF に出力でき、HTML では信頼できない入力をエスケープし、PDF は WeasyPrint で生成します。 |

### 📂 プロジェクトコード構造

```text
DeepAudit/
├── backend/app/services/
│   ├── audit_engine/
│   │   ├── agents/                  # ロールとスライス計画
│   │   ├── blackboard/              # 共有状態と証拠の照合
│   │   ├── intelligence/            # コード索引、LSP、Layer B
│   │   ├── runtime/                 # モデル呼び出し、ツール、イベント
│   │   ├── sandbox/                 # タスクコンテナとイメージ選択
│   │   ├── sast/                    # オフライン解析とシグナルの正規化
│   │   └── tools/                   # ロール別ツール
│   └── llm/                         # モデルアダプタ、経路選択、キャッシュ
├── frontend/src/pages/AgentAudit/   # V3 ターミナルワークベンチ
├── docker/sandbox/                  # モジュール式サンドボックスイメージ
└── docs/                            # 利用者・開発者・運用者向けガイド
```

[システム構成と文書一覧](docs/ARCHITECTURE.md) / [監査エンジンの実装](docs/AGENT_AUDIT_ARCHITECTURE.md)

---

## 🚀 クイックスタート

### 方法一：ワンライナーデプロイ（推奨）

ビルド済み Docker イメージを使用。コードのクローン不要、1 コマンドで起動できます：

初回起動前に、Compose を実行するシェルで `BOOTSTRAP_ADMIN_EMAIL` と `BOOTSTRAP_ADMIN_PASSWORD` をエクスポートしてください。未登録のメールアドレスと、12 文字以上かつ UTF-8 で 72 バイト以内の専用パスワードを指定します。旧デモアカウントが唯一の管理者で、初期パスワードを使っている場合も、アップグレード前に設定してください。

新規導入時は `openssl rand -hex 32` で `SECRET_KEY` を一度だけ生成して安全に保管し、起動のたびに同じ値を Compose に渡してください。アップグレード時は既存の強い鍵を引き継いでください。鍵を変更するとセッションが無効になり、旧鍵で暗号化された認証情報の再設定が必要です。

Compose を実行するシェルで `LLM_PROVIDER`、`LLM_MODEL`、`LLM_API_KEY` を設定するか、ログイン後にシステム設定でモデルを選んでください。オフラインスキャンをすべて利用するには、バックエンドが使う Docker ホストにモジュール式のサンドボックスイメージを用意してください。[イメージとビルド手順](docs/DEPLOYMENT.md#模块化沙箱镜像)

```bash
curl -fsSL https://raw.githubusercontent.com/lintsinghua/DeepAudit/master/docker-compose.prod.yml | docker compose -f - up -d
```

## 🇨🇳 中国国内向け高速デプロイ（作者実測で非常に高速）

南京大学ミラーサイトを使用して Docker イメージのプルを高速化（`ghcr.io` を `ghcr.nju.edu.cn` に置き換え）：

```bash
# 中国国内高速版 - 南京大学 GHCR ミラーサイトを使用
curl -fsSL https://raw.githubusercontent.com/lintsinghua/DeepAudit/master/docker-compose.prod.cn.yml | docker compose -f - up -d
```
<details>
<summary>イメージを手動でプル（個別にプルする場合）（クリックで展開）</summary>

```bash
# フロントエンドイメージ
docker pull ghcr.nju.edu.cn/lintsinghua/deepaudit-frontend:latest

# バックエンドイメージ
docker pull ghcr.nju.edu.cn/lintsinghua/deepaudit-backend:latest

# サンドボックスイメージ
docker pull ghcr.nju.edu.cn/lintsinghua/deepaudit-sandbox:latest
```
</details>

> 💡 ミラーソースは [南京大学オープンソースミラーサイト](https://mirrors.nju.edu.cn/) によって提供されています

<details>
<summary>💡 Docker イメージアクセラレータの設定（オプション、プル速度をさらに向上）（クリックで展開）</summary>

イメージのプルがまだ遅い場合は、Docker イメージアクセラレータを設定できます。Docker 設定ファイルを編集し、以下のミラーソースを追加してください：

**Linux / macOS**：`/etc/docker/daemon.json` を編集

**Windows**：Docker Desktop アイコンを右クリック → Settings → Docker Engine

```json
{
  "registry-mirrors": [
    "https://docker.1ms.run",
    "https://dockerproxy.com",
    "https://hub.rat.dev"
  ]
}
```

保存後、Docker サービスを再起動します：

```bash
# Linux
sudo systemctl restart docker

# macOS / Windows
# Docker Desktop アプリを再起動
```

</details>

> 🎉 **起動成功！** http://localhost:3000 にアクセスして体験を始めましょう。

---

### 方法二：コードをクローンしてデプロイ

カスタム設定や二次開発が必要なユーザー向け：

```bash
# 1. プロジェクトをクローン
git clone --branch master https://github.com/lintsinghua/DeepAudit.git && cd DeepAudit

# 2. 環境変数を設定
cp backend/env.example backend/.env
# backend/.env に SECRET_KEY、管理者の初期設定、LLM API キーを入力

# 3. ワンクリック起動
docker compose up -d
```

> 初回起動時にサンドボックスイメージが自動でビルドされるため、数分かかる場合があります。

---

## 🔧 ソースコード開発ガイド

開発者による二次開発・デバッグ向け。

### 環境要件
- Python 3.11+
- Node.js 20+
- PostgreSQL 15+
- Docker（サンドボックス用）


### 1. データベースを手動で起動

```bash
docker compose up -d redis db adminer
```

### 2. バックエンドの起動

```bash
cd backend
# 環境設定
cp env.example .env
# .env に SECRET_KEY と管理者の初期設定を入力

# uv で環境を管理（推奨）
uv sync
source .venv/bin/activate

# API サービスを起動
alembic upgrade head
uvicorn app.main:app --reload
```

### 3. フロントエンドの起動

```bash
cd frontend
# 環境設定
cp .env.example .env

pnpm install
pnpm dev
```

### 4. サンドボックス環境

リポジトリのルートで、バックエンドが使う Docker デーモンにベースイメージをビルドします。Java、Go、C/C++ などのツールは言語別の拡張イメージで追加できます。

```bash
bash docker/sandbox/build.sh base
```

---

## 🤖 Multi-Agent インテリジェント監査

### 対応する脆弱性タイプ

<table>
<tr>
<td>

| 脆弱性タイプ | 説明 |
|---------|------|
| `sql_injection` | SQL インジェクション |
| `xss` | クロスサイトスクリプティング |
| `command_injection` | コマンドインジェクション |
| `path_traversal` | パストラバーサル |
| `ssrf` | サーバーサイドリクエストフォージェリ |
| `xxe` | XML 外部エンティティインジェクション |

</td>
<td>

| 脆弱性タイプ | 説明 |
|---------|------|
| `insecure_deserialization` | 安全でないデシリアライゼーション |
| `hardcoded_secret` | ハードコードされたシークレット |
| `weak_crypto` | 脆弱な暗号アルゴリズム |
| `authentication_bypass` | 認証バイパス |
| `authorization_bypass` | 認可バイパス |
| `idor` | 安全でない直接オブジェクト参照 |

</td>
</tr>
</table>

> 📖 詳細なドキュメントは **[Agent 監査ガイド](docs/AGENT_AUDIT.md)** をご覧ください

---

## 🔌 対応 LLM プラットフォーム

<table>
<tr>
<td align="center" valign="top" width="33%">
<h3>🌍 国際プラットフォーム</h3>
<p>
OpenAI GPT-6.2 Astra / Sol / Luna<br/>
Anthropic Claude Opus 5.5 / Sonnet 5.5 / Fable 5.2<br/>
Google Gemini 4 (Carbon / Argon / Neon)<br/>
DeepSeek-V4-Pro / DeepSeek-V4.1-Flash<br/>
OpenRouter — 複数モデルの集約と Auto Router
</p>
</td>
<td align="center" valign="top" width="33%">
<h3>🇨🇳 中国国内プラットフォーム</h3>
<p>
通義千問 Qwen4-Max / Qwen3.8<br/>
智譜 GLM-5.4 / GLM-5.3<br/>
Moonshot Kimi K3.1 Pro / K3<br/>
文心一言 / MiniMax / 豆包
</p>
</td>
<td align="center" valign="top" width="33%">
<h3>🏠 ローカルデプロイ</h3>
<p>
<strong>Ollama</strong><br/>
DeepSeek-V4 / Qwen3.8 / GLM-5 / Llama<br/>
<em>社内のエンドポイントならソースコードは社内に留まります</em>
</p>
</td>
</tr>
</table>

OpenRouter は推論強度の指定とプロンプトキャッシュに対応します。リリース評価で報告されたヒット率は 80%–92%、上記の Java ベンチマークでは 82.8% でした。モデル ID は接続先が提供するものを指定します。[プラットフォーム別の設定](docs/LLM_PROVIDERS.md)

---

## 🎯 機能マトリックス

| 機能 | 内容 | モード |
| :--- | :--- | :--- |
| **決定論的コード解析** | Tree-sitter、FTS5、コールグラフ、LSP による移動、オプションの Joern / CodeQL | Agent |
| **6 段階の対抗型 Multi-Agent と HardGate** | 出典照合、独立レビュー、段階別検証 | Agent |
| **全体・範囲指定スキャン** | リスクに応じた集約、対象ファイルと除外パターンの指定 | Agent |
| **細粒度チェックポイントと再開** | スライスとレビューの進捗保存、自動再試行と手動再開 | Agent |
| **4 形式のレポート出力** | Markdown / JSON / HTML / PDF | Agent |
| 🗂️ **プロジェクト管理** | GitHub/GitLab/Gitea インポート、ZIP アップロード、10+ 言語対応 | 汎用 |
| ⚡ **即時分析** | コードスニペットを秒単位で分析、貼り付けるだけで使用可能 | 汎用 |
| 🔍 **五次元検出** | Bug / セキュリティ / パフォーマンス / スタイル / 保守性 | 汎用 |
| 💡 **What-Why-How** | 正確な位置特定 + 原因説明 + 修正提案 | 汎用 |
| 📋 **監査ルール** | OWASP Top 10 内蔵、カスタムルールセット対応 | 汎用 |
| 📝 **プロンプトテンプレート** | ビジュアル管理、中英バイリンガル対応 | 汎用 |
| ⚙️ **ランタイム設定** | ブラウザで LLM を設定、サービスの再起動不要 | 汎用 |

## 🦖 ロードマップ

- [x] 決定論的索引、オフライン SAST、オプションの Layer B
- [x] 6 段階の監査、HardGate、共有ブラックボード
- [x] 全体スキャン、チェックポイント再開、V3 ワークベンチ、4 形式の出力
- [ ] PR の差分監査と CI 連携
- [ ] 最小修正を提案する Auto-Fix PR
- [ ] 複数言語を網羅するベンチマークスイート
- [ ] MCP ツール連携

---

## 🤝 コントリビューションとコミュニティ

### コントリビューションガイド
皆さまの貢献を心より歓迎します！Issue の提出、PR、ドキュメントの改善など、何でも大歓迎です。
詳細は [CONTRIBUTING.md](./CONTRIBUTING.md) をご覧ください。

### 📬 作者への連絡

<div align="center">

**ぜひ気軽に交流・議論しましょう！技術的な質問、機能提案、コラボレーションのご意向など、皆さまとのコミュニケーションを楽しみにしています~**
（プラットフォームのカスタマイズ、コード監査サービス、技術コンサルティング、提携のご相談などはメールにてご連絡ください）
| 連絡先 | |
|:---:|:---:|
| 📧 **メール** | **lintsinghua@qq.com** |
| 🐙 **GitHub** | [@lintsinghua](https://github.com/lintsinghua) |

</div>

## 📄 ライセンス

本プロジェクトは [AGPL-3.0 License](LICENSE) の下でオープンソース化されています。

## 📈 プロジェクトの人気度

<a href="https://star-history.com/#lintsinghua/DeepAudit&Date">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=lintsinghua/DeepAudit&type=Date&theme=dark" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=lintsinghua/DeepAudit&type=Date" />
   <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=lintsinghua/DeepAudit&type=Date" />
 </picture>
</a>

---

<div align="center">
  <strong>Made with ❤️ by <a href="https://github.com/lintsinghua">lintsinghua</a></strong>
</div>

---

## 謝辞

- **バックエンドとモデル** — [FastAPI](https://fastapi.tiangolo.com/), [LiteLLM](https://litellm.ai/)
- **コード解析** — [Tree-sitter](https://tree-sitter.github.io/tree-sitter/), [Semgrep](https://semgrep.dev/), [Bandit](https://bandit.readthedocs.io/), [Gitleaks](https://github.com/gitleaks/gitleaks), [OSV-Scanner](https://google.github.io/osv-scanner/), [ast-grep](https://ast-grep.github.io/), [Joern](https://joern.io/), [CodeQL](https://codeql.github.com/)
- **レポートとフロントエンド** — [WeasyPrint](https://weasyprint.org/), [React](https://react.dev/), [Vite](https://vite.dev/), [Radix UI](https://www.radix-ui.com/), [TailwindCSS](https://tailwindcss.com/), [shadcn/ui](https://ui.shadcn.com/)

---

## ⚠️ 重要なセキュリティ声明

### 法令遵守に関する声明
1. **許可のない脆弱性テスト、ペネトレーションテスト、セキュリティ評価** はいかなるものも禁止します
2. 本プロジェクトはサイバーセキュリティの学術研究、教育、学習目的でのみ使用できます
3. 本プロジェクトを違法な目的や許可のないセキュリティテストに使用することは固く禁じます

### 脆弱性報告の責任
1. セキュリティ脆弱性を発見した場合は、速やかに合法的なルートで報告してください
2. 発見した脆弱性を利用した違法行為は固く禁じます
3. 国のサイバーセキュリティ関連法令を遵守し、サイバー空間の安全を守ってください

### 使用制限
- 許可された環境において、教育および研究目的でのみ使用可能
- 許可のないシステムに対するセキュリティテストへの使用は禁止
- 使用者は自身の行為に対してすべての法的責任を負うものとします

### 免責事項
作者は、本プロジェクトの使用によって生じたいかなる直接的・間接的損失についても責任を負いません。使用者は自身の行為に対してすべての法的責任を負うものとします。

---

## 📖 詳細なセキュリティポリシー

インストールポリシー、免責事項、コードプライバシー、API 使用のセキュリティ、脆弱性報告に関する詳細は、[DISCLAIMER.md](DISCLAIMER.md) と [SECURITY.md](SECURITY.md) をご参照ください。

### クイックリファレンス
- **コードプライバシー警告**: あなたのコードは選択した LLM プロバイダーのサーバーに送信されます
- **機密コードの取り扱い**: 機密コードはローカルモデルで処理してください
- **コンプライアンス要件**: データ保護およびプライバシー関連法令を遵守してください
- **脆弱性報告**: セキュリティ問題を発見した場合は合法的なルートで報告してください
