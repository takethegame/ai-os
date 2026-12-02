# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""The trigger registry (docs/triggers.md, complete proposal → implementation).

Pre-authorization with a capped blast radius: creation is consented
and bound to a pre-authorized capability token; conditions are a
restricted conjunction of data; templates substitute scalars only;
failure converges (retry caps, circuit breaker, cascade depth 1);
every firing is an OSAP audit event; definitions are subject-
partitioned user assets.
"""

from .conditions import OPERATORS, evaluate, validate_condition
from .registry import TriggerRegistry
from .reissue import reissue_for_restart
from .templates import fill, placeholders

__all__ = ["OPERATORS", "TriggerRegistry", "evaluate", "fill", "placeholders", "reissue_for_restart", "validate_condition"]
