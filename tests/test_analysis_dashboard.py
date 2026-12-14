from datetime import datetime

import pytest


def _get_dashboard(client, start, end, granularity="day"):
    return client.get("/analysis/dashboard", query_string={
        "start_date": start,
        "end_date": end,
        "granularity": granularity,
    })


def test_dashboard_counts_saved_samples_and_conserves_totals(super_client, temp_sample):
    for index in range(10):
        temp_sample(
            f"DASHBOARD_{index}",
            last_detect_time=datetime(2099, 5, 1),
            final_strain_name=f"类别 {index}" if index else "菌种未填写",
            collect_location=f"来源 {index}",
            last_detect_count=99,
        )
    temp_sample(
        "DASHBOARD_REPEAT", last_detect_time=datetime(2099, 5, 3, 23, 59, 59, 999999),
        final_strain_name=" 菌种未填写 ", collect_location=" 来源 0  ",
    )
    temp_sample(
        "DASHBOARD_MISSING", last_detect_time=datetime(2099, 5, 3),
        final_strain_name="   ", collect_location=None,
    )
    for label, timestamp in (("BEFORE", datetime(2099, 4, 30, 23, 59, 59)),
                             ("AFTER", datetime(2099, 5, 4)), ("UNDATED", None)):
        temp_sample(f"DASHBOARD_{label}", last_detect_time=timestamp)

    response = _get_dashboard(super_client, "2099-05-01", "2099-05-03")
    assert response.status_code == 200
    data = response.get_json()
    assert data["labels"] == ["2099-05-01", "2099-05-02", "2099-05-03"]
    assert data["totals"] == [10, 0, 2]
    assert data["summary"] == {
        "total": 12, "strain_count": 10, "location_count": 10,
        "missing_strain": 1, "missing_location": 1, "active_periods": 2,
    }

    assert data["strains"][0] == {"label": "菌种未填写", "count": 2, "kind": "named"}
    assert data["strains"][-1] == {"label": "菌种未填写", "count": 1, "kind": "missing"}
    assert [entry["label"] for entry in data["strains"][1:8]] == [f"类别 {i}" for i in range(1, 8)]
    for dimension in ("strain", "location"):
        distribution = data[f"{dimension}s"]
        assert [entry["kind"] for entry in distribution] == ["named"] * 8 + ["other", "missing"]
        assert sum(entry["count"] for entry in distribution) == data["summary"]["total"]
        assert distribution[-2]["count"] == 2
        series = data["series"][dimension]
        assert [entry["kind"] for entry in series] == ["named"] * 5 + ["other", "missing"]
        assert [sum(period) for period in zip(*(entry["data"] for entry in series))] == data["totals"]
        assert series[-2]["data"] == [5, 0, 0]
        assert series[-1]["data"] == [0, 0, 1]


@pytest.mark.parametrize("start,end,granularity,labels,totals", [
    ("2019-12-29", "2020-01-07", "week", ["2019-W52", "2020-W01", "2020-W02"], [1, 0, 1]),
    ("2019-12-29", "2020-02-01", "month", ["2019-12", "2020-01", "2020-02"], [1, 1, 0]),
])
def test_dashboard_aligns_periods_across_years(super_client, temp_sample, start, end, granularity, labels, totals):
    temp_sample("DASHBOARD_DEC", last_detect_time=datetime(2019, 12, 29))
    temp_sample("DASHBOARD_JAN", last_detect_time=datetime(2020, 1, 6))
    response = _get_dashboard(super_client, start, end, granularity)
    assert response.status_code == 200
    assert response.get_json()["labels"] == labels
    assert response.get_json()["totals"] == totals


def test_dashboard_empty_range_and_period_cap(super_client):
    response = _get_dashboard(super_client, "2096-01-01", "2096-12-31")
    assert response.status_code == 200
    data = response.get_json()
    assert len(data["labels"]) == 366
    assert data["totals"] == [0] * 366
    assert data["strains"] == data["locations"] == []
    assert data["series"] == {"strain": [], "location": []}
    assert set(data["summary"].values()) == {0}

    too_wide = _get_dashboard(super_client, "2096-01-01", "2097-01-01")
    assert too_wide.status_code == 400
    assert "366" in too_wide.get_json()["error"]
    assert _get_dashboard(super_client, "2096-01-01", "2097-01-01", "month").status_code == 200


@pytest.mark.parametrize("start,end,granularity", [
    ("", "2096-01-01", "day"),
    ("2096-01-01", "", "day"),
    ("bad", "2096-01-01", "day"),
    ("2096-01-01", "bad", "day"),
    ("2096-01-02", "2096-01-01", "day"),
    ("9999-12-31", "9999-12-31", "day"),
    ("2096-01-01", "2096-01-01", "year"),
])
def test_dashboard_rejects_invalid_filters(super_client, start, end, granularity):
    response = _get_dashboard(super_client, start, end, granularity)
    assert response.status_code == 400
    assert response.get_json()["error"]


def test_dashboard_requires_existing_analysis_permission(app, client, temp_operator, restore_permissions):
    from app.extensions import db
    from app.models.user import ROLE_OPERATOR, set_role_permissions
    from conftest import login

    assert _get_dashboard(client, "2096-01-01", "2096-01-01").status_code == 302
    with app.app_context():
        set_role_permissions(ROLE_OPERATOR, ["strain_db"])
        db.session.commit()
    assert login(client, temp_operator.username, "TestPass123").status_code == 302
    assert _get_dashboard(client, "2096-01-01", "2096-01-01").status_code == 403
