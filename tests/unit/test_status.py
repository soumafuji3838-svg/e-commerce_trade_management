import pytest

from dropship.domain.status import InvalidTransition, Status, assert_transition, can_transition, status_on_amazon_cancel

S = Status


def test_happy_path_is_allowed():
    path = [S.FETCHED, S.CHECKED_OK, S.AWAITING_MANUAL_ORDER, S.ORDERED, S.SHIPPED, S.SHIP_CONFIRMED, S.COMPLETED]
    for a, b in zip(path, path[1:]):
        assert can_transition(a, b)


@pytest.mark.parametrize("a,b", [
    (S.FETCHED, S.ORDERED),            # チェックを飛ばして発注しない
    (S.NEEDS_REVIEW, S.ORDERED),       # 要確認から直接発注しない
    (S.SHIPPED, S.ORDERED),
    (S.CANCELLED, S.FETCHED),
    (S.COMPLETED, S.NEEDS_REVIEW),
])
def test_forbidden(a, b):
    with pytest.raises(InvalidTransition):
        assert_transition(a, b)


def test_amazon_cancel_mapping():
    assert status_on_amazon_cancel(S.FETCHED) == S.CANCELLED
    assert status_on_amazon_cancel(S.AWAITING_MANUAL_ORDER) == S.CANCELLED
    assert status_on_amazon_cancel(S.ORDERED) == S.CANCEL_AFTER_ORDER
    assert status_on_amazon_cancel(S.SHIPPED) is None
    assert status_on_amazon_cancel(S.CANCELLED) is None
