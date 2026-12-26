"""Narrow, per-resource cdk-nag suppressions shared by several constructs."""

from __future__ import annotations

from cdk_nag import NagSuppressions
from constructs import IConstruct


def suppress(
    construct: IConstruct,
    rule: str,
    reason: str,
    *,
    applies_to: list[str] | None = None,
    children: bool = False,
) -> None:
    entry: dict = {"id": rule, "reason": reason}
    if applies_to:
        entry["appliesTo"] = applies_to
    NagSuppressions.add_resource_suppressions(construct, [entry], apply_to_children=children)
