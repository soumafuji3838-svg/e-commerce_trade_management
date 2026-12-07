from __future__ import annotations

import json
from datetime import datetime, timezone

from dropship.adapters.amazon.mock import MockAmazonClient, order_from_dict
from dropship.adapters.notify.console import ConsoleNotifier
from dropship.domain.sku_master import parse_sku_master
from dropship.repository.sqlite import Repository
from dropship.services.context import Context


def make_ctx(settings, fixtures_dir, orders=None, *, now="2027-01-06T10:30:00+09:00", dry_run=True, tmp_path=None):
    if orders is None:
        orders = json.loads((fixtures_dir / "orders.json").read_text(encoding="utf-8"))
    db = str(tmp_path / "t.sqlite3") if tmp_path else ":memory:"
    repo = Repository(db, dry_run=dry_run, run_id="test-run")
    amazon = MockAmazonClient([order_from_dict(d) for d in orders])
    skus = parse_sku_master(fixtures_dir / "sku_master.csv", set(settings.suppliers)).skus
    fixed = datetime.fromisoformat(now).astimezone(timezone.utc)
    return Context(settings=settings, repo=repo, amazon=amazon, notifier=ConsoleNotifier(), skus=skus,
                   clock=lambda: fixed)


def order_dict(order_id="503-9000000-0000001", *, sku="NICOTT-KB-3SET", qty=1, price=5690, postal="100-0001",
               state="東京都", purchased="2027-01-06T10:00:00+09:00", ship_by="2027-01-08T23:59:59+09:00",
               status="Unshipped", buyer="buyer-x", address=True, shipping=0, total=None, **extra):
    d = {
        "amazon_order_id": order_id, "amazon_status": status, "purchased_at": purchased, "ship_by": ship_by,
        "order_total": total if total is not None else price + shipping, "shipping_charged": shipping,
        "items": [{"order_item_id": order_id[-4:] + "1", "sku": sku, "quantity": qty, "item_price": price}],
        "buyer_key": buyer,
    }
    if address:
        d["address"] = {"name": "テスト 太郎", "postal_code": postal, "state": state,
                        "address_lines": ["テスト町1-1"], "phone": "03-0000-0000"}
    d.update(extra)
    return d
