# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 The AI OS Authors
"""The distribution channel (roadmap #5; ADR-0004: channels are plural).

The manifest format and signature discipline are the OSAP protocol;
this channel is one swappable reference channel with fail-closed
publish verification, update checks, pull-based revocation, and a
full-catalog export so no user is ever locked in.
"""

from .channel import Channel, _version_key
from .installer import Installer

__all__ = ["Channel", "Installer"]
