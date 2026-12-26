from superstore_agent.cache import Cache, key
from superstore_agent.metrics import MetricRequest, MetricsEngine


def test_the_least_recently_used_entry_goes_first():
    cache = Cache(size=2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.get("a")
    cache.put("c", 3)
    assert (cache.get("a"), cache.get("b"), cache.get("c")) == (1, None, 3)


def test_entries_expire():
    now = [0.0]
    cache = Cache(ttl_seconds=10, clock=lambda: now[0])
    cache.put("a", 1)
    now[0] = 10
    assert cache.get("a") == 1
    now[0] = 10.1
    assert cache.get("a") is None
    assert (cache.hits, cache.misses) == (1, 1)


def test_the_key_ignores_field_order_but_not_values():
    assert key({"a": 1, "b": 2}) == key({"b": 2, "a": 1})
    assert key({"a": 1}) != key({"a": 2})


def test_the_same_request_is_computed_once(db):
    engine = MetricsEngine(db)
    first = engine.query(MetricRequest(metrics=["sales"], dimensions=["region"]))
    again = engine.query(MetricRequest(metrics=["sales"], dimensions=["region"], limit=50))
    assert again is first and engine.cache.hits == 1
    assert engine.query(MetricRequest(metrics=["profit"], dimensions=["region"])) is not first
