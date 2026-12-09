"""Per-domain rate limit shared by all workers, on real PostgreSQL."""

import threading
from datetime import UTC, datetime, timedelta

import pytest

from app.fetch.rate_limit import acquire, domain_key


@pytest.mark.parametrize(
    ("url", "key"),
    [
        ("https://a.example.co.uk/x", "example.co.uk"),
        ("https://b.example.co.uk/y", "example.co.uk"),
        ("https://www.example.com/", "example.com"),
        ("https://news.blog.example.com/", "example.com"),
        ("http://93.184.215.14/", "93.184.215.14"),
        ("https://localhost-like/", "localhost-like"),
    ],
)
def test_domain_key_is_the_registrable_domain(url: str, key: str) -> None:
    assert domain_key(url) == key


def test_second_request_to_a_domain_waits_for_the_interval(factory) -> None:  # type: ignore[no-untyped-def]
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    with factory() as db:
        assert acquire(db, "example.com", 2.0, now) == 0.0
        assert acquire(db, "example.com", 2.0, now) == 2.0
        assert acquire(db, "example.com", 2.0, now + timedelta(seconds=1)) == 3.0
        assert acquire(db, "other.org", 2.0, now) == 0.0  # other domains are independent
        # Once the slot has passed there is no wait.
        assert acquire(db, "example.com", 2.0, now + timedelta(seconds=60)) == 0.0


def test_subdomains_share_one_limit(factory) -> None:  # type: ignore[no-untyped-def]
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    with factory() as db:
        assert acquire(db, domain_key("https://a.example.co.uk/"), 5.0, now) == 0.0
        assert acquire(db, domain_key("https://b.example.co.uk/"), 5.0, now) == 5.0


def test_concurrent_workers_are_serialised(factory) -> None:  # type: ignore[no-untyped-def]
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    waits: list[float] = []
    lock = threading.Lock()
    barrier = threading.Barrier(4)

    def worker() -> None:
        barrier.wait()
        with factory() as db:
            wait = acquire(db, "busy.example", 2.0, now)
        with lock:
            waits.append(wait)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(waits) == [0.0, 2.0, 4.0, 6.0]
