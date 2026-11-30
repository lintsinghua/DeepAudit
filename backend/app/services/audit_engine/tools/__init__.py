"""Role-scoped tools for the DeepAudit agent runtime."""

from .registry import AuditToolContext, build_tools_for_role

__all__ = ["AuditToolContext", "build_tools_for_role"]
