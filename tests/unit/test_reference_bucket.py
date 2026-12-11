from konekogate.limits.reference_bucket import TokenBucket


def test_starts_full_and_charges() -> None:
    b = TokenBucket.full(60, now_ms=0)
    assert b.take(0, 60) == 0
    assert b.tokens == 0


def test_rejects_with_correct_retry_after() -> None:
    b = TokenBucket.full(60, now_ms=0)  # 60 per minute = 1 per second
    b.take(0, 60)
    assert b.take(0, 1) == 1000
    assert b.take(500, 1) == 500
    assert b.take(1000, 1) == 0


def test_refill_is_capped_at_capacity() -> None:
    b = TokenBucket.full(60, now_ms=0)
    b.take(0, 10)
    assert b.take(10 * 60_000, 61) > 0  # an hour later it still holds only 60


def test_rejection_does_not_charge() -> None:
    b = TokenBucket.full(10, now_ms=0)
    assert b.take(0, 11) > 0
    assert b.tokens == 10


def test_settle_can_go_negative_and_refund() -> None:
    b = TokenBucket.full(100, now_ms=0)
    b.take(0, 100)
    b.settle(0, 50)  # the answer used 50 more tokens than reserved
    assert b.tokens == -50
    b.settle(0, -200)  # refunds never go above capacity
    assert b.tokens == 100
