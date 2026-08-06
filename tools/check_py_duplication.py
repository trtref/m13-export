#!/usr/bin/env python3
"""Rule #23 Python duplication report.

The blocking repository-wide ratchet is ``check_shared_helper_reuse.py``.
This language-specific entry point remains for focused diagnostics.

@req SR-MAINTAINABILITY-DUP-001
"""

from __future__ import annotations

import sys

from _duplication_gate import DOMAIN_CONFIGS, run_domain_cli


def main() -> int:
    return run_domain_cli(DOMAIN_CONFIGS["python"])


if __name__ == "__main__":
    sys.exit(main())
