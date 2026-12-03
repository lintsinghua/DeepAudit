"""GitHub Flavored Markdown reports for file-by-file scan tasks."""

import html
import json
import re
from collections import Counter
from collections.abc import Collection
from datetime import UTC, datetime
from typing import Any

from app.utils.redaction import redact_secrets

_SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}
_ISSUE_TYPES = ("security", "bug", "performance", "style", "maintainability")


def _text(value: str) -> str:
    """Keep untrusted metadata and prose inside their own Markdown field."""
    line = " ".join(redact_secrets(value).splitlines())
    return re.sub(r"([\\`*_\[\]~|#])", r"\\\1", html.escape(line, quote=False))


def _backticks(value: str, minimum: int) -> str:
    longest = max((len(run[0]) for run in re.finditer(r"`+", value)), default=0)
    return "`" * max(minimum, longest + 1)


def _inline_code(value: str) -> str:
    value = " ".join(redact_secrets(value).splitlines())
    ticks = _backticks(value, 1)
    pad = " " if value.startswith(("`", " ")) or value.endswith(("`", " ")) else ""
    return f"{ticks}{pad}{value}{pad}{ticks}"


def _explanation(value: str) -> str:
    # ZIP scans store XAI as JSON. Repository scans can also store plain text.
    try:
        data = json.loads(value)
    except ValueError:
        return _text(value)
    fields = data.get("xai", data) if isinstance(data, dict) else data
    if isinstance(fields, dict):
        labels = {"what": "问题", "why": "原因", "how": "修复", "learn_more": "参考资料"}
        parts = [
            f"- **{label}**: {_text(fields[key])}"
            for key, label in labels.items()
            if isinstance(fields.get(key), str) and fields[key]
        ]
        if parts:
            return "\n".join(parts)
    return _text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False))


def _distribution(label: str, categories: Collection[str], counts: Counter[str]) -> list[str]:
    # Imported tasks may contain additional categories. Keep their counts visible.
    names = [*categories, *sorted(counts.keys() - set(categories))]
    return [
        f"| {label} | 数量 |",
        "| --- | ---: |",
        *(f"| {_text(name)} | {counts[name]} |" for name in names),
    ]


def _category(issue: dict[str, Any], field: str) -> str:
    return (issue.get(field) or "").strip().lower() or "unknown"


def build_task_markdown_report(
    task: dict[str, Any], issues: list[dict[str, Any]], project: str = "项目"
) -> str:
    score = task.get("quality_score")
    score_label = f"{score:.1f}/100" if score is not None else "—"
    lines = [
        "# DeepAudit 逐文件扫描报告",
        "",
        f"- **项目名称**: {_text(project)}",
        f"- **任务 ID**: {_inline_code(task.get('id') or '—')}",
        f"- **分支**: {_inline_code(task.get('branch_name') or '—')}",
        f"- **任务状态**: {_inline_code(task.get('status') or '—')}",
        f"- **质量评分**: {score_label}",
        f"- **已扫描文件 / 总文件数**: {task.get('scanned_files') or 0}/{task.get('total_files') or 0}",
        f"- **代码总行数**: {task.get('total_lines') or 0}",
        f"- **导出时间 (UTC)**: {datetime.now(UTC).isoformat()}",
        "",
        f"## 问题汇总（{len(issues)}）",
        "",
    ]
    severities = Counter(_category(issue, "severity") for issue in issues)
    types = Counter(_category(issue, "issue_type") for issue in issues)
    lines.extend(_distribution("严重程度", _SEVERITY_RANK, severities))
    lines.append("")
    lines.extend(_distribution("问题类型", _ISSUE_TYPES, types))
    lines.extend(["", "## 问题明细", ""])
    if not issues:
        lines.append("暂无问题记录。")

    ordered = sorted(
        issues,
        key=lambda issue: _SEVERITY_RANK.get(_category(issue, "severity"), len(_SEVERITY_RANK)),
    )
    for index, issue in enumerate(ordered, 1):
        title = issue.get("title") or issue.get("message") or "未命名问题"
        location = issue.get("file_path") or "—"
        if issue.get("line_number") is not None:
            location += f":{issue['line_number']}"
            if issue.get("column_number") is not None:
                location += f":{issue['column_number']}"
        elif issue.get("column_number") is not None:
            location += f" (列 {issue['column_number']})"
        lines.extend(
            [
                f"### {index}. [{_text(_category(issue, 'severity').upper())}] {_text(title)}",
                "",
                f"- **问题类型**: {_inline_code(_category(issue, 'issue_type'))}",
                f"- **处理状态**: {_inline_code(issue.get('status') or '—')}",
                f"- **位置**: {_inline_code(location)}",
                "",
            ]
        )
        description = issue.get("description") or issue.get("message")
        if description:
            lines.extend([f"**问题描述**: {_text(description)}", ""])
        if issue.get("code_snippet"):
            code = redact_secrets(issue["code_snippet"])
            fence = _backticks(code, 3)
            lines.extend(["**代码片段**", "", fence, code.removesuffix("\n"), fence, ""])
        if issue.get("suggestion"):
            lines.extend([f"**修复建议**: {_text(issue['suggestion'])}", ""])
        if issue.get("ai_explanation"):
            lines.extend(["**AI 解释**", "", _explanation(issue["ai_explanation"]), ""])

    return "\n".join(lines).rstrip("\n") + "\n"
