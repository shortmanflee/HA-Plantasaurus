"""Status classification and parsing helpers, without Home Assistant."""

from __future__ import annotations

import pytest

from custom_components.plantasaurus.models import MetricBounds, Snapshot, version_tuple
from custom_components.plantasaurus.status import classify

from .common import FIXTURE


def _bounds(
    lo: float | None, hi: float | None, *, conflict: bool = False
) -> MetricBounds:
    return MetricBounds(
        metric="soil_moisture",
        label="Soil moisture",
        unit="%",
        min=lo,
        max=hi,
        conflict=conflict,
        min_limited_by=(),
        max_limited_by=(),
        source="plant_monitor",
    )


@pytest.mark.parametrize(
    ("bounds", "has_source", "value", "expected"),
    [
        (_bounds(30, 60), True, 45, "ok"),
        (_bounds(30, 60), True, 30, "ok"),  # limits are inclusive
        (_bounds(30, 60), True, 60, "ok"),
        (_bounds(30, 60), True, 29.9, "low"),
        (_bounds(30, 60), True, 60.1, "high"),
        (_bounds(30, None), True, 999, "ok"),  # only a minimum
        (_bounds(None, 60), True, 0, "ok"),  # only a maximum
        (_bounds(30, 60), True, None, None),  # sensor with no reading
        (_bounds(30, 60), False, None, "no_sensor"),
        (_bounds(None, None), True, 45, "no_range"),
        (None, True, 45, "no_range"),
        (_bounds(70, 60, conflict=True), True, 65, "conflict"),
        (_bounds(70, 60, conflict=True), False, None, "conflict"),
    ],
)
def test_classify(
    bounds: MetricBounds | None, has_source: bool, value: float | None, expected: str
) -> None:
    assert classify(bounds, has_source=has_source, value=value) == expected


@pytest.mark.parametrize(
    ("version", "expected"),
    [("0.2.0", (0, 2, 0)), ("1.10", (1, 10)), ("0.3.0rc1", (0, 3, 0)), ("", (0,))],
)
def test_version_tuple(version: str, expected: tuple[int, ...]) -> None:
    assert version_tuple(version) == expected


def test_snapshot_parse_ignores_unknown_fields() -> None:
    data = {**FIXTURE, "something_new": [1, 2, 3]}
    data["spots"] = [{**FIXTURE["spots"][0], "future_field": True}]
    snapshot = Snapshot.parse(data)
    assert snapshot.server_id == FIXTURE["server"]["id"]
    assert list(snapshot.spots) == [2]
    assert snapshot.spots[2].irrigation_zone.problem == "deleted"
    assert snapshot.plants[5].ranges["soil_moisture"] == {"min": 30, "max": 70}
