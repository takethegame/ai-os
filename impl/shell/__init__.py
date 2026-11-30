# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""The shell: consent surface, task dashboard, notification center.

Presentation only — every trust decision stays in the OSAP protocol
layer (consent receipts signed by the PCS, subscription authorization
in the EventBroker). ADR-0004: the shell has zero protocol-outside
privilege; a third-party shell implementing the same rendering
commitments is equally valid.
"""

from .consent import ConsentShell, REQUIRED_VIEW_FIELDS
from .dashboard import NotificationCenter, TaskDashboard

__all__ = ["ConsentShell", "NotificationCenter", "REQUIRED_VIEW_FIELDS", "TaskDashboard"]
