# DeepAudit - 誰もが持てる AI 監査チーム、脆弱性発見を身近に 🦸‍♂️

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
  <a href="README.md">English</a> | <a href="README_CN.md">简体中文</a> | <strong>日本語</strong>
</p>

</div>

<div align="center">
  <img src="docs/assets/DeepAudit.gif" alt="DeepAudit Demo" width="90%">
</div>

## 📰 News

> [!IMPORTANT]
> **2026-11-30｜[DeepAudit v4.0.0 正式リリース](https://github.com/lintsinghua/DeepAudit/releases/tag/v4.0.0) — 基盤アーキテクチャを全面刷新**

詳細：[ベンチマーク評価](#-ベンチマーク評価)

| OWASP 総合スコア | 再現率 (TPR) | 偽陽性率 (FPR) | 適合率 (Precision) | F1 スコア | 満点 CWE カテゴリ | 実稼働時間 / 費用 |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **93.0%** | **93.0%** *(132/142)* | **0.0%** *(0/132)* | **100.0%** | **96.4%** | **8 / 11 カテゴリ 100%** | **35m 49s · ~US$2.44** |

- **基盤アーキテクチャの全面刷新（RAG から決定論的コード解析へ）**：従来のチャンク分割 RAG / ChromaDB / LangChain パイプラインを全面廃止し、**2 層の決定論的コード解析**（Tree-sitter AST・SQLite FTS5・コールグラフ・オンデマンド LSP・オフライン SAST、オプションで Joern CPG / CodeQL）と**6 段階の対抗型マルチエージェントエンジン**（`Baseline → Architect → Parallel Hunt → Critic → Verifier → Report`）へ一新。**HardGate ソース検証**、**Shared Blackboard**、増分チェックポイントからの再開、4 形式レポート出力を統合しました。
- **バイリンガル UI と拡張 LLM エコシステム**：英語 / 中国語の UI をワンクリックで切り替え可能。20 社の主要プロバイダーおよび SSRF 保護付き OpenAI 互換カスタム中継エンドポイントに対応しました。
- **既定ブランチの変更**：`v4.0.0` より既定ブランチを `master` に移行し、すべてのデプロイ手順を更新しました（詳細は [v4.0.0 Release Notes](https://github.com/lintsinghua/DeepAudit/releases/tag/v4.0.0) を参照）。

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
<strong>監査フローログ</strong><br/><br/>
<img src="docs/assets/README-show/审计流日志.png" alt="監査フローログ" width="95%"><br/>
<em>Agent の思考と実行プロセスをリアルタイムで確認</em>
</td>
<td width="50%" align="center">
<strong>スマートダッシュボード</strong><br/><br/>
<img src="docs/assets/README-show/仪表盘.png" alt="ダッシュボード" width="95%"><br/>
<em>プロジェクトのセキュリティ状況を一目で把握</em>
</td>
</tr>
<tr>
<td width="50%" align="center">
<strong>即時分析</strong><br/><br/>
<img src="docs/assets/README-show/即时分析.png" alt="即時分析" width="95%"><br/>
<em>コード貼り付け / ファイルアップロードで、数秒で結果を取得</em>
</td>
<td width="50%" align="center">
<strong>プロジェクト管理</strong><br/><br/>
<img src="docs/assets/README-show/项目管理.png" alt="プロジェクト管理" width="95%"><br/>
<em>GitHub/GitLab/Gitea からのインポート、複数プロジェクトの協調管理</em>
</td>
</tr>
</table>

<div align="center">

### 📊 プロフェッショナルレポート

<img src="docs/assets/README-show/审计报告示例.png" alt="監査レポート" width="90%">

*Agent 監査レポートは Markdown / JSON / HTML / PDF をサポート（図はファイル単位スキャンモードであり、Agent モードのレポートではありません）*

</div>

---

## 🏆 CVE 脆弱性の発見実績

<div align="center">

### **DeepAudit（クローズドソース版）で発見した脆弱性のうち、OpenClaw の 6 件を含む 55 件に CVE 番号が付与されました 🦞**
### **17 の著名なオープンソースプロジェクトが対象**

</div>

#### OpenClaw 🦞 脆弱性発掘の成果

DeepAudit の内部テスト版は [OpenClaw](https://github.com/openclaw/openclaw) プロジェクトに対して深度セキュリティ監査を実施し、**6 件のセキュリティ脆弱性**を発見しました。いずれも公式に確認され、セキュリティアドバイザリ（GHSA）が公開されています。コマンドインジェクション、署名検証バイパス、リモートコード実行、認証情報漏洩、リソース枯渇、機密情報漏洩など複数の High レベル脆弱性を含みます。

| CVE 番号 | GHSA 番号 | プロジェクト | 人気度 | 脆弱性タイプ | CVSS |
|:---|:---|:---|:---:|:---|:----:|
| [CVE-2026-32974](https://nvd.nist.gov/vuln/detail/CVE-2026-32974) | [GHSA-g353-mgv3-8pcj](https://github.com/advisories/GHSA-g353-mgv3-8pcj) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Signature Verification Bypass | 8.6 |
| [CVE-2026-32920](https://nvd.nist.gov/vuln/detail/CVE-2026-32920) | [GHSA-99qw-6mr3-36qr](https://github.com/advisories/GHSA-99qw-6mr3-36qr) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Code Execution | 8.4 |
| [CVE-2026-33575](https://nvd.nist.gov/vuln/detail/CVE-2026-33575) | [GHSA-7h7g-x2px-94hj](https://github.com/advisories/GHSA-7h7g-x2px-94hj) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Credential Exposure | 7.5 |
| [CVE-2026-32917](https://nvd.nist.gov/vuln/detail/CVE-2026-32917) | [GHSA-g2f6-pwvx-r275](https://github.com/openclaw/openclaw/security/advisories/GHSA-g2f6-pwvx-r275) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Command Injection | 9.8 |
| [CVE-2026-32980](https://nvd.nist.gov/vuln/detail/CVE-2026-32980) | [GHSA-jq3f-vjww-8rq7](https://github.com/openclaw/openclaw/security/advisories/GHSA-jq3f-vjww-8rq7) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Resource Exhaustion | 7.5 |
| [CVE-2026-32982](https://nvd.nist.gov/vuln/detail/CVE-2026-32982) | [GHSA-xwcj-hwhf-h378](https://github.com/openclaw/openclaw/security/advisories/GHSA-xwcj-hwhf-h378) | OpenClaw | [![Stars](https://img.shields.io/github/stars/openclaw/openclaw?style=social)](https://github.com/openclaw/openclaw/stargazers) | Information Disclosure | 7.5 |

| CVE 番号 | プロジェクト | 人気度 | 脆弱性タイプ | CVSS |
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

[完全な CVE リストを見る](CVEList.md)

> *上記の脆弱性は、DeepAudit チームメンバーの [@lintsinghua](https://github.com/lintsinghua) および [@ez-lbz](https://github.com/ez-lbz) が DeepAudit を用いて発見したものです。*
>
> DeepAudit を使用して脆弱性を発見された方は、ぜひ [Issue #135](https://github.com/lintsinghua/DeepAudit/issues/135) にてフィードバックをお寄せください。

---

## 📊 ベンチマーク評価

**OWASP BenchmarkJava v1.2 — 274 ケース（OWASP スコア：93.0% · TPR：93.0% · FPR：0.0% · 適合率：100.0% · F1：96.4% · 8/11 カテゴリ 100.0%）**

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
| **全体（マクロ / マイクロ）** | | **132** | **10** | **0** | **132** | **93.0%** | **0.0%** | **93.0%** |

> **標本と採点。** OWASP BenchmarkJava v1.2 の 2,740 ケースから Hamilton 最大剰余法により 10%（274 ケース、`seed=42`、陽性 142・陰性 132）を層化抽出しました。監査入力からは正解の `.xml` メタデータ、`expectedresults-1.2.csv`、webapp ヒントを除外し、`helpers/` と `pom.xml` を保持しています。カテゴリ別スコアは `TPR − FPR`、総合スコアは 11 カテゴリの等重み平均（Macro Youden's J）、その他は全ケース集計です。[OWASP Benchmark](https://owasp.org/www-project-benchmark/)
>
> **実測条件。** v4.0.0 を `standard` エンジン、`max_concurrency=12`、Critic と Verifier を有効にしてエンドツーエンド実行。35/35 スライス、207/207 件の SAST シグナル、313/313 サブエージェントを 35m 49s で完走しました。使用量は 48.2M トークン、プロンプトキャッシュヒット率 82.8%、OpenRouter 経由の `deepseek/deepseek-v4.1-flash-1017` で費用は約 US$2.44 です。

---

## ⚡ プロジェクト概要と主要機能

**DeepAudit v4.0.0** は静的スキャンの警告を、根拠となるファイル・シンボル・ファイル横断コールパスへ結び付けます。リポジトリまたは ZIP を取り込むと決定論的インデックスを構築し、リスクに応じてスライスを配分、すべての候補を独立レビュー・検証して根拠チェーン・修正提案・カバレッジ・実使用量付きレポートを出力します。

| 主要機能 | v4.0.0 の実現方式 | モード |
| :--- | :--- | :--- |
| **決定論的コード解析** | Tree-sitter AST、SQLite FTS5、コールグラフ、オンデマンド LSP ナビゲーション、オプションで Joern CPG / CodeQL データフロー解析 | Agent |
| **6 段階対抗型 Multi-Agent + HardGate** | HardGate がソース引用を厳密検証し、Critic と Verifier が Shared Blackboard 上で独立レビュー・検証 | Agent |
| **リポジトリ全体集約スキャンとチェックポイント** | リスク別に関連ファイルを集約、対象/除外範囲指定とスライス単位の永続チェックポイントによる自動再試行・再開 | Agent |
| **4 形式レポート出力** | 根拠チェーン、最小修正 diff、カバレッジ、コストを含む Markdown / JSON / HTML / PDF エクスポート | Agent |
| **プロジェクト管理** | GitHub / GitLab / Gitea インポート、ZIP アップロード、10 以上の言語に対応 | 共通 |
| **即時分析とファイル単位スキャン** | コードスニペットの秒速診断および小規模コード向けファイル単位スキャン | 共通 |
| **5 次元検出と What-Why-How** | バグ / セキュリティ / 性能 / スタイル / 保守性の 5 軸で箇所特定・原因解説・修正提案を提示 | 共通 |
| **監査ルールとプロンプトテンプレート** | OWASP Top 10:2025（デフォルト・2021 互換セット保持）内蔵＋カスタムルール、バイリンガル対応プロンプトのビジュアル管理 | 共通 |
| **ランタイム設定とバイリンガル UI** | 再起動不要で 20 以上の LLM プロバイダー・カスタム中継・ローカル Ollama を設定可能。英語 / 中国語 UI 対応 | 共通 |

---

## 🏗️ システムアーキテクチャ

### 全体アーキテクチャ図

<div align="center">
<img src="docs/assets/README-show/架构图.png" alt="DeepAudit v4.0.0 アーキテクチャ図" width="90%">
</div>

### 🔄 監査ワークフロー

| フェーズ | 入力・処理・出力 |
| :--- | :--- |
| 1. **Baseline** | CodeIndex が Tree-sitter と SQLite FTS5 で AST・シンボル索引・コールグラフを構築。Docker サンドボックスが言語別にオフライン SAST（Semgrep、Bandit、Gitleaks、OSV-Scanner、Gosec、Cppcheck、PHPStan）を実行し、任意で Joern CPG / CodeQL を併用。 |
| 2. **Architect** | 外部エントリポイントと認証・検証などの防御機構を特定し、テイント仕様を記録してファイル横断コールチェーン沿いの優先スライスを設計。 |
| 3. **Parallel Hunt** | リスク別にスライスを集約し、対象範囲の関連ファイルと SAST シグナルを 100% カバー。並列 Hunter が `submit_candidate_finding` と `complete_slice` で根拠を提出、HardGate が検証しカスタムルールで亜種を探索。 |
| 4. **Critic** | 独立したコンテキストで候補を再審査し、誤検知を除外して深刻度を校正。同一ファイル内の候補は逐次審査して相互重複除外を防止。 |
| 5. **Verifier** | 独立してサンドボックス回帰テスト（Tier B）またはファイル横断の静的根拠チェーン検証（Tier C）を実行し、修正ガイドと最小修正 diff を出力。 |
| 6. **Report** | セキュリティスコア、スライスカバレッジ、コストを集計し、Markdown / JSON / HTML（エスケープ済み） / PDF（WeasyPrint）で出力。 |

### 🛡️ 対応する脆弱性タイプ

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
| `xxe` | XML 外部実体参照インジェクション |

</td>
<td>

| 脆弱性タイプ | 説明 |
|---------|------|
| `insecure_deserialization` | 安全でないデシリアライゼーション |
| `hardcoded_secret` | ハードコードされた機密情報 |
| `weak_crypto` | 弱い暗号アルゴリズム |
| `authentication_bypass` | 認証バイパス |
| `authorization_bypass` | 認可バイパス |
| `idor` | 安全でない直接オブジェクト参照 |

</td>
</tr>
</table>

### 📂 プロジェクトコード構造

```text
DeepAudit/
├── backend/app/services/
│   ├── audit_engine/
│   │   ├── agents/                  # 役割分担とスライス計画
│   │   ├── blackboard/              # 共有黒板と HardGate 根拠検証
│   │   ├── intelligence/            # コード索引、LSP、Layer B
│   │   ├── runtime/                 # モデル呼び出し、ツールプロトコル、イベント
│   │   ├── sandbox/                 # タスクコンテナとイメージルーティング
│   │   ├── sast/                    # オフラインスキャンとシグナル正規化
│   │   └── tools/                   # 役割別監査ツール
│   └── llm/                         # 20+ モデルアダプタ、ルーティング、キャッシュ
├── frontend/src/pages/AgentAudit/   # V3 ターミナルワークベンチ
├── docker/sandbox/                  # モジュラーサンドボックスイメージ
└── docs/                            # ユーザー・開発・運用ドキュメント
```

関連ドキュメント：[システムアーキテクチャ](docs/ARCHITECTURE.md) · [エンジン実装](docs/AGENT_AUDIT_ARCHITECTURE.md) · [Agent 監査ガイド](docs/AGENT_AUDIT.md)

---

## 🔌 対応 LLM プラットフォーム

<table>
<tr>
<td align="center" valign="top" width="33%">
<strong>国際・アグリゲーター</strong>
<p>
OpenAI · Anthropic Claude · Google Gemini<br/>
xAI · Mistral AI · Azure OpenAI<br/>
OpenRouter（マルチモデル &amp; Auto Router）<br/>
SiliconFlow · Groq · Together AI · Fireworks AI
</p>
</td>
<td align="center" valign="top" width="33%">
<strong>中国プラットフォーム</strong>
<p>
DeepSeek（V4-Pro / V4.1-Flash）<br/>
Tongyi Qwen（Qwen4-Max / Qwen3.8）<br/>
Zhipu GLM（GLM-5.4 / GLM-5.3）<br/>
Moonshot Kimi · Baidu Wenxin · MiniMax · Doubao
</p>
</td>
<td align="center" valign="top" width="33%">
<strong>ローカル &amp; カスタム中継</strong>
<p>
<strong>Ollama</strong>（DeepSeek / Qwen / GLM / Llama）<br/>
<em>ソースコードは完全にオンプレミスで保持</em><br/>
<strong>OpenAI 互換カスタム中継</strong><br/>
<em>DNS/IP SSRF 保護付きパブリック HTTPS 対応</em>
</p>
</td>
</tr>
</table>

OpenRouter および主要フラッグシップエンドポイントはネイティブ推論強度とプロンプトキャッシュに対応しています（実測キャッシュヒット率 80%–92%、Java ベンチマーク 82.8%）。詳細は [LLM プラットフォーム設定](docs/LLM_PROVIDERS.md) を参照してください。

---

## 🚀 クイックスタート

### 方法一：ワンライナー Docker デプロイ（推奨）

ビルド済みイメージを使用し、リポジトリのクローン不要で起動できます。初回起動前に Compose を実行するシェルで以下をエクスポートしてください：

- `BOOTSTRAP_ADMIN_EMAIL` と `BOOTSTRAP_ADMIN_PASSWORD`：未登録メールと 12〜72 UTF-8 バイトの専用パスワード。既存デモアカウントからの移行は [管理者初期化ガイド](docs/DEPLOYMENT.md#初始化管理员) を参照。
- `SECRET_KEY`：`openssl rand -hex 32` で生成して安全に保管し、毎回同じ値を使用してください。詳細は [署名鍵設定](docs/DEPLOYMENT.md#配置签名密钥)。
- `LLM_PROVIDER`、`LLM_MODEL`、`LLM_API_KEY`（任意。サインイン後にブラウザ設定からも登録可能）。完全なオフライン SAST には [モジュラーサンドボックスイメージ](docs/DEPLOYMENT.md#模块化沙箱镜像) が必要です。

```bash
# グローバル版（GHCR）
curl -fsSL https://raw.githubusercontent.com/lintsinghua/DeepAudit/master/docker-compose.prod.yml | docker compose -f - up -d

# 中国国内高速版（南京大学 GHCR ミラー：ghcr.nju.edu.cn）
curl -fsSL https://raw.githubusercontent.com/lintsinghua/DeepAudit/master/docker-compose.prod.cn.yml | docker compose -f - up -d
```

<details>
<summary>中国ミラー詳細・個別イメージ取得・Docker レジストリ高速化（クリックして展開）</summary>

ミラーは [南京大学オープンソースミラーサイト](https://mirrors.nju.edu.cn/) により提供されています。個別取得が必要な場合：

```bash
docker pull ghcr.nju.edu.cn/lintsinghua/deepaudit-frontend:latest
docker pull ghcr.nju.edu.cn/lintsinghua/deepaudit-backend:latest
docker pull ghcr.nju.edu.cn/lintsinghua/deepaudit-sandbox:latest
```

Docker レジストリミラーを設定する場合（Linux/macOS は `/etc/docker/daemon.json`、Windows は Docker Desktop → Settings → Docker Engine）：

```json
{
  "registry-mirrors": [
    "https://docker.1ms.run",
    "https://dockerproxy.com",
    "https://hub.rat.dev"
  ]
}
```

保存後、Docker サービスを再起動してください（Linux は `sudo systemctl restart docker`、macOS/Windows は Docker Desktop を再起動）。

</details>

> 起動後は **http://localhost:3000** にアクセスしてサインインしてください。

### 方法二：クローンしてデプロイ

カスタム設定や二次開発を行う場合に適しています：

```bash
# 1. リポジトリをクローン
git clone --branch master https://github.com/lintsinghua/DeepAudit.git && cd DeepAudit

# 2. backend/.env を初期化（初回起動時は SECRET_KEY、BOOTSTRAP_ADMIN_EMAIL、BOOTSTRAP_ADMIN_PASSWORD が必須）
cp backend/env.example backend/.env
# 32 バイトのランダム SECRET_KEY を生成して書き込み（openssl rand -hex 32 の出力を手動設定しても可）
sed -i.bak "s|^SECRET_KEY=$|SECRET_KEY=$(openssl rand -hex 32)|" backend/.env && rm -f backend/.env.bak
# backend/.env を編集し、BOOTSTRAP_ADMIN_EMAIL、BOOTSTRAP_ADMIN_PASSWORD（12〜72 バイト）と任意の LLM API キーを設定

# 3. 起動（初回起動時はサンドボックスイメージを構築し、フロントエンドはバックエンドのヘルスチェック通過後に起動します）
docker compose up -d

# 4. 起動確認（起動に失敗した場合はログで未設定項目やエラー内容を確認）
docker compose ps
docker compose logs --tail=50 backend
```

### 方法三：ローカルソース開発

要件：**Python 3.11+**、**Node.js 20+**、**PostgreSQL 15+**、**Docker**（サンドボックス用）。

```bash
# 1. データベース等の起動
docker compose up -d redis db adminer

# 2. バックエンド起動
cd backend
cp env.example .env   # SECRET_KEY と BOOTSTRAP_ADMIN_* を設定
uv sync && source .venv/bin/activate
alembic upgrade head
uvicorn app.main:app --reload

# 3. フロントエンド起動（別ターミナル）
cd frontend
cp .env.example .env
pnpm install && pnpm dev

# 4. ベースサンドボックスイメージをビルド（リポジトリルートで実行、言語拡張は任意）
bash docker/sandbox/build.sh base
```

---

## 🦖 ロードマップ

- [x] 決定論的インデックス、オフライン SAST、任意の Layer B（Joern / CodeQL）
- [x] 6 段階監査、HardGate、共有黒板
- [x] リポジトリ全体集約スキャン、チェックポイント再開、V3 ワークベンチ、4 形式レポート
- [x] 英語 / 中国語 UI 完全対応および 20+ LLM プロバイダー / カスタム中継対応
- [ ] PR 増分監査と CI 統合
- [ ] 最小修正パッチ付き Auto-Fix PR 生成
- [ ] 多言語対応ベンチマーク評価スイート
- [ ] MCP ツール統合

---

## 🤝 コントリビューションとコミュニティ

Issue の報告、PR の提出、ドキュメントの改善などあらゆる貢献を歓迎します。詳細は [CONTRIBUTING.md](./CONTRIBUTING.md) をご覧ください。

### 📬 作者への連絡

<div align="center">

**技術的な議論、機能提案、カスタマイズ、コード監査サービスや協業のご相談をお待ちしています。**

| 連絡方法 | 詳細 |
|:---:|:---:|
| **メール** | **lintsinghua@qq.com** |
| **GitHub** | [@lintsinghua](https://github.com/lintsinghua) |

</div>

## 📈 プロジェクトの人気度

<a href="https://star-history.com/#lintsinghua/DeepAudit&Date">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="docs/images/star-history-dark.svg" />
   <source media="(prefers-color-scheme: light)" srcset="docs/images/star-history-light.svg" />
   <img alt="Star History Chart" src="docs/images/star-history-light.svg" />
 </picture>
</a>

## 📄 ライセンス

本プロジェクトは [AGPL-3.0 License](LICENSE) の下でオープンソース化されています。

## 謝辞

- **バックエンドとモデル** — [FastAPI](https://fastapi.tiangolo.com/), [LiteLLM](https://litellm.ai/)
- **コード解析** — [Tree-sitter](https://tree-sitter.github.io/tree-sitter/), [Semgrep](https://semgrep.dev/), [Bandit](https://bandit.readthedocs.io/), [Gitleaks](https://github.com/gitleaks/gitleaks), [OSV-Scanner](https://google.github.io/osv-scanner/), [ast-grep](https://ast-grep.github.io/), [Joern](https://joern.io/), [CodeQL](https://codeql.github.com/)
- **レポートとフロントエンド** — [WeasyPrint](https://weasyprint.org/), [React](https://react.dev/), [Vite](https://vite.dev/), [Radix UI](https://www.radix-ui.com/), [TailwindCSS](https://tailwindcss.com/), [shadcn/ui](https://ui.shadcn.com/)

---

## ⚠️ セキュリティ・法令遵守および免責事項

- **正当な許可範囲での利用**：本プロジェクトはサイバーセキュリティの学術研究・教育・正当な許可を得た環境での評価のみを目的としています。無許可の脆弱性テスト・ペネトレーションテスト・違法利用は厳禁です。
- **コードプライバシー**：クラウド LLM やカスタム中継を利用する場合、対象コードスニペットは設定されたエンドポイントに送信されます。機密コードにはローカルモデル（Ollama 等）を使用し、データ保護法令を遵守してください。
- **脆弱性報告の責任**：発見した脆弱性は正当な手順で責任ある報告を行い、違法行為に悪用しないでください。
- **免責事項**：利用者は自身の行為に対して一切の法的責任を負い、作者は本プロジェクトの利用により生じた直接・間接の損害について責任を負いません。詳細は [DISCLAIMER.md](DISCLAIMER.md) および [SECURITY.md](SECURITY.md) を参照してください。

---

<div align="center">
  <strong>Made by <a href="https://github.com/lintsinghua">lintsinghua</a></strong>
</div>
