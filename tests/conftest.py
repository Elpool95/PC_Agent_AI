# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT
"""Configurazione condivisa pytest: registra il tier (smoke/sanity/regression) in reports/junit.xml."""

import pytest

_TIERS = ("smoke", "sanity", "regression")


@pytest.fixture(autouse=True)
def _record_junit_test_tier(request, record_property):
    """Registra i marker smoke/sanity/regression come property nel report JUnit XML."""
    trovati = [m for m in _TIERS if request.node.get_closest_marker(m) is not None]
    if not trovati:
        trovati = ["regression"]
    record_property("test_tiers", ",".join(trovati))
    record_property("primary_tier", trovati[0])
