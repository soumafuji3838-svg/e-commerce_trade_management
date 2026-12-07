"""SP-API の本物の実装（骨組み）。

各操作のリクエスト・レスポンスの形は、実装する手順の直前に最新の公式リファレンスで確認してから書く
（設計書 0章 #1, #5, #6）。確認前の操作は NotImplementedError を出す。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

from ...domain.models import Order
from ...infra.retry import RateLimiter, RetryableError, RetryPolicy, call_with_retry
from .base import ShipmentConfirmation

LWA_TOKEN_URL = "https://api.amazon.com/auth/o2/token"


class SpApiError(Exception):
    pass


class SpApiClient:
    def __init__(self, *, max_retries: int = 5):
        self.client_id = os.environ.get("LWA_CLIENT_ID", "")
        self.client_secret = os.environ.get("LWA_CLIENT_SECRET", "")
        self.refresh_token = os.environ.get("LWA_REFRESH_TOKEN", "")
        self.endpoint = os.environ.get("SPAPI_ENDPOINT", "https://sellingpartnerapi-fe.amazon.com")
        self.marketplace_id = os.environ.get("SPAPI_MARKETPLACE_ID", "A1VC38T7YXB528")
        if not (self.client_id and self.client_secret and self.refresh_token):
            raise SpApiError("LWA の認証情報が .env にありません")
        self.policy = RetryPolicy(max_retries=max_retries)
        self._token: str | None = None
        self._token_exp = 0.0
        self.limiters: dict[str, RateLimiter] = {}

    def _access_token(self) -> str:
        if self._token and time.time() < self._token_exp - 60:
            return self._token
        body = urllib.parse.urlencode({
            "grant_type": "refresh_token", "refresh_token": self.refresh_token,
            "client_id": self.client_id, "client_secret": self.client_secret,
        }).encode()
        req = urllib.request.Request(LWA_TOKEN_URL, data=body, method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        data = self._send(req, "lwa")
        self._token = data["access_token"]
        self._token_exp = time.time() + int(data.get("expires_in", 3600))
        return self._token

    def _send(self, req: urllib.request.Request, label: str) -> dict:
        def once() -> dict:
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    raw = r.read()
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as e:
                if e.code == 429 or e.code >= 500:
                    ra = e.headers.get("Retry-After")
                    raise RetryableError(f"HTTP {e.code}", float(ra) if ra else None) from e
                # エラー本文に個人情報が含まれる可能性があるため、本文はログに出さない
                raise SpApiError(f"{label}: HTTP {e.code}") from e
            except (urllib.error.URLError, TimeoutError) as e:
                raise RetryableError(f"接続エラー: {type(e).__name__}") from e

        return call_with_retry(once, self.policy, label=label)

    def request(self, method: str, path: str, *, limiter: str, rate: float, burst: int,
                query: dict | None = None, body: dict | None = None) -> dict:
        lim = self.limiters.setdefault(limiter, RateLimiter(rate, burst))
        lim.acquire()
        url = self.endpoint + path + ("?" + urllib.parse.urlencode(query, doseq=True) if query else "")
        req = urllib.request.Request(
            url, method=method, data=json.dumps(body).encode() if body is not None else None,
            headers={"x-amz-access-token": self._access_token(), "Content-Type": "application/json"},
        )
        return self._send(req, limiter)

    # --- 以下、公式リファレンス確認後に実装 ---
    def search_orders(self, updated_after: datetime) -> list[Order]:
        raise NotImplementedError("Orders API v2026-01-01 searchOrders: リファレンス確認後に実装（設計書 0章 #1）")

    def confirm_shipment(self, c: ShipmentConfirmation) -> None:
        """Orders API v0 confirmShipment（2026-12時点で廃止予定一覧に含まれていない）。

        本番で使う前に、公式リファレンスでリクエスト形式とレート制限を再確認すること（設計書 0章 #5）。
        """
        body = {
            "marketplaceId": self.marketplace_id,
            "packageDetail": {
                "packageReferenceId": "1",
                "carrierCode": c.carrier_code,
                "carrierName": c.carrier_name,
                "trackingNumber": c.tracking_number,
                "shipDate": f"{c.ship_date.isoformat()}T09:00:00+09:00",
                "orderItems": [{"orderItemId": i} for i in c.order_item_ids],
            },
        }
        self.request("POST", f"/orders/v0/orders/{c.amazon_order_id}/shipmentConfirmation",
                     limiter="confirmShipment", rate=2, burst=10, body=body)

    def set_listing_quantity(self, sku: str, quantity: int) -> None:
        """Listings Items API patchListingsItem で出品者出荷の在庫数を更新する。

        本番で使う前に、公式リファレンスで productType の指定方法と属性名を再確認すること。
        """
        seller_id = os.environ.get("SPAPI_SELLER_ID", "")
        if not seller_id:
            raise SpApiError("SPAPI_SELLER_ID が .env にありません")
        body = {
            "productType": "PRODUCT",
            "patches": [{
                "op": "replace",
                "path": "/attributes/fulfillment_availability",
                "value": [{"fulfillment_channel_code": "DEFAULT", "quantity": quantity}],
            }],
        }
        self.request("PATCH", f"/listings/2021-08-01/items/{seller_id}/{urllib.parse.quote(sku, safe='')}",
                     limiter="patchListingsItem", rate=5, burst=5,
                     query={"marketplaceIds": self.marketplace_id}, body=body)

