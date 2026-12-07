from datetime import datetime

from dropship.domain.status import Status
from dropship.services.fetch_orders import fetch_orders
from dropship.services.precheck import precheck_orders
from tests.helpers import make_ctx, order_dict


def _snap(ctx, sku="NICOTT-KB-3SET", status="on_sale"):
    ctx.repo.add_snapshot(sku=sku, observed_at=datetime.fromisoformat("2027-01-06T09:00:00+09:00"),
                          source="csv", sale_status=status, quantity=None, wholesale_price_incl_tax=1000)


def test_fixture_flow(settings, fixtures_dir):
    ctx = make_ctx(settings, fixtures_dir)
    _snap(ctx)
    fetch_orders(ctx)
    r = precheck_orders(ctx)
    assert r.ok == ["503-0000001-0000001"]
    assert list(r.review) == ["503-0000002-0000002"]   # 対応表にないSKU
    assert ctx.repo.get_order("503-0000003-0000003")["status"] == Status.WAITING_PAYMENT  # 支払待ちは判定しない
    # 要確認の通知が出ている（個人情報なし）
    level, title, lines = ctx.notifier.sent[-1]
    assert level == "warning" and "要確認" in title
    assert all("テスト" not in x for x in lines)
    # 判定結果と監査ログが残る
    assert len(ctx.repo.latest_check_results("503-0000001-0000001")) == 10
    actions = [a["action"] for a in ctx.repo.audit_trail("order", "503-0000001-0000001")]
    assert actions == ["fetched", "status_changed"]


def test_repeat_orders_from_same_address(settings, fixtures_dir):
    orders = [order_dict(f"503-{i}", buyer=f"b{i}", purchased=f"2027-01-06T0{i}:00:00+09:00") for i in range(1, 4)]
    ctx = make_ctx(settings, fixtures_dir, orders)
    _snap(ctx)
    fetch_orders(ctx)
    r = precheck_orders(ctx)
    # 同じ住所から3件 → 3件とも要確認（どれが正当か人が判断する）
    assert r.ok == [] and sorted(r.review) == ["503-1", "503-2", "503-3"]
    assert "連続注文" in r.review["503-3"][0]


def test_two_orders_from_same_address_are_ok(settings, fixtures_dir):
    orders = [order_dict(f"503-{i}", buyer=f"b{i}", purchased=f"2027-01-06T0{i}:00:00+09:00") for i in range(1, 3)]
    ctx = make_ctx(settings, fixtures_dir, orders)
    _snap(ctx)
    fetch_orders(ctx)
    assert precheck_orders(ctx).ok == ["503-1", "503-2"]


def test_rerun_does_not_recheck(settings, fixtures_dir):
    ctx = make_ctx(settings, fixtures_dir, [order_dict("503-1")])
    _snap(ctx)
    fetch_orders(ctx)
    precheck_orders(ctx)
    r2 = precheck_orders(ctx)
    assert r2.ok == [] and r2.review == {}


def test_excluded_region_order_is_not_auto_ordered(settings, fixtures_dir):
    ctx = make_ctx(settings, fixtures_dir, [order_dict("503-1", postal="060-0001", state="北海道"),
                                            order_dict("503-2", postal="900-0001", state="沖縄県", buyer="b2")])
    _snap(ctx)
    fetch_orders(ctx)
    r = precheck_orders(ctx)
    assert r.ok == []
    assert "配送対象外" in " ".join(r.review["503-1"]) and "配送対象外" in " ".join(r.review["503-2"])
