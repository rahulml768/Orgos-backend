#!/usr/bin/env python3
"""Seed Marketing workflow templates into workflow_templates (idempotent upsert)."""

from app.services.workflow.workflow_service import WorkflowService


def main() -> None:
    count = WorkflowService().sync_marketing_templates()
    print(f"Synced {count} Marketing workflow templates.")


if __name__ == "__main__":
    main()
