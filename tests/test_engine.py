import subprocess
import sys
from pathlib import Path

import pytest

from engine import InvalidFeature, SmartSwapEngine, ToolNotFound, expand_query

ROOT = Path(__file__).resolve().parents[1]


def names(r):
    return [x["tool_name"] for x in r["recommendations"]]


# ---------------------------------------------------------------- data integrity
def test_catalog_is_valid(eng):
    assert not eng.df.tool_name.str.lower().duplicated().any()
    assert len(eng.df) == 36


def test_no_constant_feature_columns(eng):
    assert all(eng.df[c].nunique() > 1 for c in eng.feature_cols)
    assert "has_api" not in eng.feature_cols


def test_features_are_category_specific(eng):
    monitoring = {f["id"] for f in eng.features_for_category("Monitoring")}
    assert not monitoring & {"has_kanban", "has_gantt", "has_time_tracking", "has_offline_mode"}
    assert "has_kanban" in {f["id"] for f in eng.features_for_category("Project Management")}


def test_open_source_is_free_and_self_hostable(eng):
    oss = eng.df[eng.df.license_type == "Open Source"]
    assert (oss.base_price_user_month == 0).all() and (oss.is_self_hostable == 1).all()


def test_new_relic_pricing_is_flagged(eng):
    r = eng.recommend("Datadog", 10, 1000, [], "", limit=10)
    nr = [x for x in r["recommendations"] if x["tool_name"] == "New Relic"][0]
    assert nr["pricing_note"]


def test_bad_catalog_rejected(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("tool_name,category,license_type,base_price_user_month,min_seats,description,has_x\n"
                   "A,C,L,-1,1,d,1\nB,C,L,1,1,d,0\n")
    with pytest.raises(ValueError):
        SmartSwapEngine(bad)


def test_engine_loads_from_any_cwd(tmp_path):
    code = f"import sys; sys.path.insert(0, r'{ROOT}'); from engine import SmartSwapEngine; SmartSwapEngine()"
    assert subprocess.run([sys.executable, "-c", code], cwd=tmp_path, capture_output=True).returncode == 0


# ---------------------------------------------------------------- happy path + hard constraints
def test_basic_shape(eng):
    r = eng.recommend("Jira", 10, 1000, [], "")
    assert r["current_monthly_cost"] == 77.5 and len(r["recommendations"]) == 3
    assert all(0 <= x["match_score"] <= 100 and x["tool_name"] != "Jira" for x in r["recommendations"])


def test_same_category_only(eng):
    cat = eng.df.set_index("tool_name").category
    for t in ["Jira", "Salesforce", "Datadog"]:
        assert all(cat[n] == cat[t] for n in names(eng.recommend(t, 10, 10_000, [], "")))


def test_budget_is_hard_constraint(eng):
    assert all(x["monthly_cost"] == 0 for x in eng.recommend("Jira", 10, 0, [], "")["recommendations"])


def test_must_have_is_hard_constraint(eng):
    df = eng.df.set_index("tool_name")
    for n in names(eng.recommend("Jira", 10, 1000, ["has_sso"], "")):
        assert df.loc[n, "has_sso"] == 1


def test_min_seats_respected(eng):
    assert eng.recommend("Jira", 1, 1000, [], "")["current_monthly_cost"] == 77.5


def test_deterministic(eng):
    f = lambda: names(eng.recommend("Jira", 10, 500, [], "kanban"))
    assert f() == f()


def test_limit(eng):
    assert len(eng.recommend("Jira", 10, 1000, [], "", limit=5)["recommendations"]) == 5


# ---------------------------------------------------------------- previously reported bugs
def test_name_is_stripped_and_never_recommends_itself(eng):
    r = eng.recommend("  jIrA  ", 10, 1000, [], "")
    assert r["current_tool"] == "Jira" and "Jira" not in names(r)


def test_unknown_feature_rejected(eng):
    with pytest.raises(InvalidFeature):
        eng.recommend("Jira", 10, 100, ["has_nonexistent"], "")


def test_unknown_tool_rejected(eng):
    with pytest.raises(ToolNotFound):
        eng.recommend("Nope", 10, 100, [], "")


def test_no_query_does_not_double_count_features(eng):
    b = eng.recommend("Jira", 10, 1000, [], "")["recommendations"][0]["breakdown"]
    assert b["semantic_score"] is None and b["weights"]["semantic"] == 0
    assert b["weights"]["features"] + b["weights"]["cost"] == 100


def test_query_uses_all_three_weights(eng):
    b = eng.recommend("Jira", 10, 1000, [], "kanban")["recommendations"][0]["breakdown"]
    assert b["semantic_score"] is not None and sum(b["weights"].values()) == 100


@pytest.mark.parametrize("q", ["free", "cheap", "I need something like Jira but free", "open source self-hosted"])
def test_semantic_understands_free_and_cheap(eng, q):
    r = eng.recommend("Jira", 10, 1000, [], q, limit=3)["recommendations"]
    assert max(x["breakdown"]["semantic_score"] for x in r) > 0
    assert all(x["monthly_cost"] == 0 for x in r[:1])


def test_expand_query_matches_whole_words_only():
    assert "free" in expand_query("cheap")
    assert expand_query("freedom") == "freedom"


def test_cost_increase_is_reported_not_hidden(eng):
    r = eng.recommend("Plane", 10, 1000, [], "", limit=10)["recommendations"]
    pricey = [x for x in r if x["monthly_cost"] > 0]
    assert pricey and all(x["monthly_savings"] < 0 and x["annual_savings"] < 0 for x in pricey)


def test_free_current_tool_ranks_free_alternatives_first(eng):
    r = eng.recommend("Plane", 10, 1000, [], "", limit=10)["recommendations"]
    costs = [x["monthly_cost"] > 0 for x in r]
    assert costs == sorted(costs)            # every free tool is listed before any paid one
    assert r[0]["monthly_cost"] == 0


def test_only_cheaper_filter(eng):
    r = eng.recommend("Trello", 10, 1000, [], "", only_cheaper=True, limit=10)
    assert all(x["monthly_cost"] <= r["current_monthly_cost"] for x in r["recommendations"])


def test_no_results_has_consistent_schema(eng):
    r = eng.recommend("Jira", 10, 0, ["has_sso"], "")
    assert r["recommendations"] == [] and r["message"] and r["suggestion"] and r["current_tool"] == "Jira"


def test_superset_tool_not_automatically_best(eng):
    """Coverage + cosine: a tool that keeps everything must outrank one that drops half."""
    r = eng.recommend("Basecamp", 10, 10_000, [], "", limit=10)["recommendations"]
    scores = {x["tool_name"]: x["breakdown"]["feature_score"] for x in r}
    lost = {x["tool_name"]: len(x["trade_offs_lost"]) for x in r}
    best = max(scores, key=scores.get)
    assert lost[best] == min(lost.values())


def test_migration_claims_not_blanket(eng):
    known = eng.estimate_migration_friction("Jira", "Linear", "Commercial SaaS")
    generic = eng.estimate_migration_friction("Trello", "Asana", "Commercial SaaS")
    assert known["verified"] and not generic["verified"] and generic["level"] == "Unverified"
