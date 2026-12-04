from gfms.core.graph import Edge, InfluenceGraph


def test_propagation_respects_sign_and_elasticity() -> None:
    graph = InfluenceGraph()
    graph.add(Edge("port", "factory", -1, 50, lag_days=2))
    scheduled = graph.propagate("port", -400, day_index=1)
    assert scheduled == [(3, "factory", 200)]
    assert graph.pop_due(2) == []
    assert graph.pop_due(3) == [("factory", 200)]


def test_edge_saturation_bounds_propagation() -> None:
    graph = InfluenceGraph()
    graph.add(Edge("oil", "airline", -1, 500, lag_days=1, max_abs_bps=120))
    scheduled = graph.propagate("oil", 1_000, 0)
    assert scheduled[0][2] == -120


def test_no_edge_means_no_propagation() -> None:
    graph = InfluenceGraph()
    assert graph.propagate("unknown", 500, 0) == []


def test_negative_lag_is_rejected() -> None:
    graph = InfluenceGraph()
    try:
        graph.add(Edge("a", "b", 1, 100, lag_days=-1))
    except ValueError:
        return
    raise AssertionError("负滞后应被拒绝")
