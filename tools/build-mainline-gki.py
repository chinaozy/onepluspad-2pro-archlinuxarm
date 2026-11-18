#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Package mainline GKI boot triplet via upstream tool with resolved workspace."""
import os
import sys

from lib.arch_workspace import WS, require_upstream

upstream = require_upstream()
os.environ.setdefault('ERHAI_WORKSPACE', str(WS))
script = upstream / 'tools' / 'build-mainline-gki.py'
os.execv(sys.executable, [sys.executable, str(script), *sys.argv[1:]])
