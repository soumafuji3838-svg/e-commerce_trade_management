"""コマンドの入口。`dropship --help` で一覧を表示。"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path

from .adapters.amazon.mock import MockAmazonClient
from .adapters.notify.console import ConsoleNotifier
from .adapters.suppliers.api_adapter import ApiAdapter
from .adapters.suppliers.csv_adapter import CsvAdapter
from .adapters.suppliers.email_adapter import EmailAdapter
from .adapters.suppliers.manual import ManualAdapter
from .config import ConfigError, Settings, load_settings
from .domain.region import REGION_LABELS
from .domain.sku_master import load_sku_master_with_fallback, parse_sku_master
from .domain.status import LABELS, Status
from .infra.lock import AlreadyRunning, job_lock
from .infra.logging import setup_logging
from .repository.sqlite import Repository
from .services import place_orders as po_service
from .services import review as review_service
from .services.context import Context
from .services.fetch_orders import fetch_orders
from .services.precheck import precheck_orders
from .services import tracking as tracking_service
from .services.alerts import deadline_alerts
from .services import inventory_sync
from .services import maintenance
from .services.report import send_daily_report
from .services import listing_service


def load_dotenv(path: Path) -> None:
    """.env を読み込む（既に環境変数があればそちらを優先）。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


def db_path(settings: Settings, dry_run: bool) -> Path:
    """ドライランは別のDBファイルを使い、本番データを汚さない。"""
    p = settings.paths["db"]
    return p.with_name(p.stem + ".dryrun" + p.suffix) if dry_run else p


def build_context(args, *, actor: str = "system") -> Context:
    root = Path(args.root)
    load_dotenv(root / ".env")
    s = load_settings(root)
    dry_run = s.dry_run if args.dry_run is None else args.dry_run
    repo = Repository(db_path(s, dry_run), dry_run=dry_run, run_id=uuid.uuid4().hex[:12], actor=actor)

    client = s.raw.get("amazon", {}).get("client", "mock")
    if client == "mock":
        src = s.raw.get("amazon", {}).get("mock_orders_file")
        amazon = MockAmazonClient.from_json(root / src) if src else MockAmazonClient()
    else:
        from .adapters.amazon.spapi import SpApiClient
        amazon = SpApiClient(max_retries=s.max_retries)

    if s.notify_channel == "slack" and os.environ.get("SLACK_WEBHOOK_URL"):
        from .adapters.notify.slack import SlackNotifier
        notifier = SlackNotifier()
    else:
        notifier = ConsoleNotifier()

    master = s.paths["sku_master"]
    result = load_sku_master_with_fallback(master, s.paths["db"].parent / "sku_master.lastgood.csv",
                                           set(s.suppliers))
    if result.errors:
        notifier.send("SKU対応表にエラーがあります", result.errors[:20], level="error")
    return Context(settings=s, repo=repo, amazon=amazon, notifier=notifier, skus=result.skus)


def supplier_adapters(ctx: Context) -> dict:
    return {
        "manual": ManualAdapter(),
        "csv": CsvAdapter(ctx.settings.paths["outbox"] / "supplier_csv",
                          lambda oid: po_service.load_address(ctx, oid)),
        "email": EmailAdapter(),
        "api": ApiAdapter(),
    }


# ---------------- コマンド ----------------

def cmd_run_orders(args) -> int:
    ctx = build_context(args)
    mode = "ドライラン" if ctx.dry_run else "本番"
    with job_lock(ctx.settings.paths["db"].parent / "locks", "orders"):
        f = fetch_orders(ctx)
        p = precheck_orders(ctx)
        o = po_service.place_orders(ctx, supplier_adapters(ctx))
        maintenance.record_heartbeat(ctx, "orders")
    print(f"[{mode}] 新規{len(f.new)}件 / 更新{len(f.updated)}件 / 取得エラー{len(f.errors)}件")
    print(f"[{mode}] チェックOK {len(p.ok)}件 / 要確認 {len(p.review)}件")
    print(f"[{mode}] 発注 {len(o.placed)}件 / 手動発注待ち {len(o.awaiting_manual)}件 / 発注失敗 {len(o.failed)}件")
    print(f"発注一覧: {o.manual_list}")
    return 0


def cmd_run_tracking(args) -> int:
    ctx = build_context(args)
    mode = "ドライラン" if ctx.dry_run else "本番"
    with job_lock(ctx.settings.paths["db"].parent / "locks", "tracking"):
        imp = tracking_service.import_tracking_inbox(ctx)
        conf = tracking_service.confirm_shipments(ctx)
        maintenance.record_heartbeat(ctx, "tracking")
    print(f"[{mode}] 追跡番号 取り込み{len(imp.imported)}件 / 重複{len(imp.duplicates)}件 / エラー{len(imp.errors)}件")
    print(f"[{mode}] 出荷通知 成功{len(conf.confirmed)}件 / 送信せず（ドライラン）{len(conf.dry_run)}件 / 失敗{len(conf.failed)}件")
    return 0


def cmd_run_inventory(args) -> int:
    ctx = build_context(args)
    mode = "ドライラン" if ctx.dry_run else "本番"
    with job_lock(ctx.settings.paths["db"].parent / "locks", "inventory"):
        imp = inventory_sync.import_supplier_status_inbox(ctx)
        r = inventory_sync.sync_listings(ctx)
        maintenance.record_heartbeat(ctx, "inventory")
    print(f"[{mode}] 販売状況 取り込み{imp.imported}件 / エラー{len(imp.errors)}件")
    print(f"[{mode}] 在庫数の変更{len(r.changed)}件 / 価格・利益率の注意{len(r.alerts)}件 / エラー{len(r.errors)}件")
    for d in r.changed:
        print(f"  {d.sku}: 在庫{d.quantity}（{d.reason}）")
    return 0


def cmd_report(args) -> int:
    from datetime import date
    ctx = build_context(args)
    rep = send_daily_report(ctx, date.fromisoformat(args.date) if args.date else None)
    print(f"{rep.day}: 受注{rep.orders}件 売上{rep.sales:,}円 推定利益{rep.profit:,}円")
    return 0


def cmd_maintenance(args) -> int:
    ctx = build_context(args)
    with job_lock(ctx.settings.paths["db"].parent / "locks", "maintenance"):
        r = maintenance.apply_pii_retention(ctx)
        path = maintenance.backup_db(ctx)
    print(f"個人情報 削除{len(r.purged)}件 / 削除予定を設定{len(r.scheduled)}件 / 完了{len(r.completed)}件")
    print(f"バックアップ: {path}")
    return 0


def cmd_health(args) -> int:
    ctx = build_context(args)
    limits = ctx.settings.raw.get("health", {}).get("max_minutes_since_success", {})
    problems = maintenance.check_health(ctx, {k: int(v) for k, v in limits.items()})
    print("問題なし" if not problems else "\n".join(problems))
    return 1 if problems else 0


def cmd_listing_generate(args) -> int:
    ctx = build_context(args)
    r = listing_service.generate(ctx, args.sku or None)
    print(f"下書き作成 {len(r.drafts)}件 / 作成せず {len(r.rejected)}件 → {r.summary_csv}")
    for d in r.drafts:
        print(f"  ✅ {d.sku}  {d.price:,}円  {d.title}")
        for w in d.warnings:
            print(f"      注意: {w}")
    for d in r.rejected:
        print(f"  ⛔ {d.sku}")
        for e in d.errors:
            print(f"      - {e}")
    return 0


def cmd_listing_approve(args) -> int:
    ctx = build_context(args, actor=args.by)
    v = listing_service.approve(ctx, args.sku, by=args.by)
    print(f"{args.sku} の版 {v} を承認しました。セラーセントラルに貼り付けてください。")
    return 0


def cmd_listing_reject(args) -> int:
    return _with_actor(args, lambda c: listing_service.reject(c, args.sku, by=args.by, reason=args.reason))


def cmd_tracking_add(args) -> int:
    from datetime import date
    ctx = build_context(args, actor=args.by)
    d = date.fromisoformat(args.date) if args.date else None
    outcome = tracking_service.add_tracking(ctx, args.order_id, args.carrier, args.tracking, d, actor=args.by)
    print("登録しました。" if outcome == "imported" else "すでに登録済みです。")
    return 0


def cmd_alerts(args) -> int:
    ctx = build_context(args)
    r = deadline_alerts(ctx)
    print(f"期限切れ{len(r.overdue)}件 / 今日まで{len(r.today)}件 / 明日まで{len(r.tomorrow)}件")
    return 0


def _local(ctx: Context, iso: str | None) -> str:
    """DB（UTC）の日時を日本時間の表示にする。"""
    from datetime import datetime
    return datetime.fromisoformat(iso).astimezone(ctx.tz).strftime("%Y-%m-%d %H:%M") if iso else "不明"


def cmd_review_list(args) -> int:
    ctx = build_context(args)
    items = review_service.list_reviews(ctx)
    if not items:
        print("要確認の注文はありません。")
        return 0
    for it in items:
        print(f"■ {it.order_id}  [{it.status}]  {it.order_total:,}円  地域:{REGION_LABELS.get(it.region, it.region)}"
              f"  出荷期限:{_local(ctx, it.ship_by)}")
        for r in it.reasons:
            print(f"    - {r}")
    print("\n対応: dropship review approve <注文ID> --by <名前>   … 確認のうえ発注に進める")
    print("      dropship review recheck <注文ID> --by <名前>   … 対応表などを直したので再チェック")
    print("      dropship review cancel <注文ID> --by <名前> --reason <理由>   … 発注しない")
    return 0


def _with_actor(args, fn) -> int:
    ctx = build_context(args, actor=args.by)
    fn(ctx)
    print("記録しました。")
    return 0


def cmd_review_approve(args) -> int:
    return _with_actor(args, lambda c: review_service.approve(c, args.order_id, by=args.by, note=args.note or ""))


def cmd_review_recheck(args) -> int:
    return _with_actor(args, lambda c: review_service.recheck(c, args.order_id, by=args.by))


def cmd_review_cancel(args) -> int:
    return _with_actor(args, lambda c: review_service.cancel(c, args.order_id, by=args.by, reason=args.reason))


def cmd_po_list(args) -> int:
    ctx = build_context(args)
    path = po_service.write_manual_list(ctx)
    rows = ctx.repo.orders_in(Status.AWAITING_MANUAL_ORDER)
    print(f"発注待ち（手動）: {len(rows)}件 → {path}")
    for r in rows:
        print(f"  {r['amazon_order_id']}  出荷期限:{_local(ctx, r['ship_by'])}")
    return 0


def cmd_po_mark_placed(args) -> int:
    return _with_actor(args, lambda c: po_service.mark_placed(c, args.order_id, supplier_ref=args.ref, by=args.by))


def cmd_po_address(args) -> int:
    """発注のために住所を画面に表示する（ファイルには残さない）。"""
    ctx = build_context(args, actor=args.by)
    addr = po_service.load_address(ctx, args.order_id)
    if addr is None:
        print("住所が保存されていません。セラーセントラルの注文詳細で確認してください。")
        return 1
    ctx.repo.audit("order", args.order_id, "pii_viewed", {"purpose": "仕入先への発注"}, actor=args.by)
    print(f"〒{addr['postal_code']} {addr['state']} {' '.join(addr['address_lines'])}")
    print(f"{addr['name']} 様  TEL {addr.get('phone') or '（なし）'}")
    return 0


def cmd_audit_show(args) -> int:
    ctx = build_context(args)
    for a in ctx.repo.audit_trail("order", args.order_id):
        st = f"{LABELS.get(a['from_status'], a['from_status']) or ''} → {LABELS.get(a['to_status'], a['to_status']) or ''}" \
            if a["to_status"] else ""
        dr = " [ドライラン]" if a["dry_run"] else ""
        print(f"{a['at']}  {a['actor']:<10} {a['action']:<22} {st}{dr}")
        detail = json.loads(a["detail_json"])
        if detail:
            print(f"    {json.dumps(detail, ensure_ascii=False)}")
    return 0


def cmd_sku_validate(args) -> int:
    root = Path(args.root)
    s = load_settings(root)
    r = parse_sku_master(s.paths["sku_master"], set(s.suppliers))
    if r.ok:
        print(f"OK: {len(r.skus)}件のSKUを読み込みました。")
        return 0
    print("エラーがあります:")
    for e in r.errors:
        print(f"  - {e}")
    return 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dropship", description="Amazon ドロップシッピング注文処理")
    p.add_argument("--root", default=".", help="プロジェクトのフォルダ（既定: 現在のフォルダ）")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--dry-run", dest="dry_run", action="store_true", default=None, help="ドライランで実行")
    g.add_argument("--no-dry-run", dest="dry_run", action="store_false", help="本番として実行")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("run-orders", help="注文取得→チェック→発注 を1回実行").set_defaults(fn=cmd_run_orders)

    sub.add_parser("run-tracking", help="追跡番号CSVの取り込み→Amazonへ出荷通知").set_defaults(fn=cmd_run_tracking)
    sub.add_parser("run-inventory", help="販売状況CSVの取り込み→Amazonの在庫数に反映").set_defaults(fn=cmd_run_inventory)
    a = sub.add_parser("report", help="日次レポートを通知（既定: 前日分）")
    a.add_argument("--date", help="対象日 YYYY-MM-DD"); a.set_defaults(fn=cmd_report)
    sub.add_parser("maintenance", help="個人情報の削除・DBバックアップ（毎日深夜）").set_defaults(fn=cmd_maintenance)
    sub.add_parser("health", help="定期処理が止まっていないか確認").set_defaults(fn=cmd_health)
    sub.add_parser("alerts", help="出荷期限アラートを確認・通知").set_defaults(fn=cmd_alerts)
    tr = sub.add_parser("tracking", help="追跡番号").add_subparsers(dest="sub", required=True)
    a = tr.add_parser("add", help="追跡番号を手入力で登録")
    a.add_argument("order_id"); a.add_argument("carrier", help="例: 佐川急便")
    a.add_argument("tracking"); a.add_argument("--date", help="出荷日 YYYY-MM-DD（省略時は今日）")
    a.add_argument("--by", required=True); a.set_defaults(fn=cmd_tracking_add)

    rv = sub.add_parser("review", help="要確認の注文").add_subparsers(dest="sub", required=True)
    rv.add_parser("list", help="要確認の一覧").set_defaults(fn=cmd_review_list)
    a = rv.add_parser("approve", help="確認のうえ発注に進める")
    a.add_argument("order_id"); a.add_argument("--by", required=True); a.add_argument("--note")
    a.set_defaults(fn=cmd_review_approve)
    a = rv.add_parser("recheck", help="もう一度自動チェックする")
    a.add_argument("order_id"); a.add_argument("--by", required=True); a.set_defaults(fn=cmd_review_recheck)
    a = rv.add_parser("cancel", help="発注しない")
    a.add_argument("order_id"); a.add_argument("--by", required=True); a.add_argument("--reason", required=True)
    a.set_defaults(fn=cmd_review_cancel)

    po = sub.add_parser("po", help="仕入先への発注").add_subparsers(dest="sub", required=True)
    po.add_parser("list", help="手動の発注待ち一覧").set_defaults(fn=cmd_po_list)
    a = po.add_parser("mark-placed", help="仕入先サイトで発注したことを記録")
    a.add_argument("order_id"); a.add_argument("--ref", required=True, help="仕入先の注文番号")
    a.add_argument("--by", required=True); a.set_defaults(fn=cmd_po_mark_placed)
    a = po.add_parser("address", help="発注用に配送先を表示（閲覧は監査ログに残る）")
    a.add_argument("order_id"); a.add_argument("--by", required=True); a.set_defaults(fn=cmd_po_address)

    ls = sub.add_parser("listing", help="出品文言").add_subparsers(dest="sub", required=True)
    a = ls.add_parser("generate", help="出品文言の下書きを作る（SKU省略で全件）")
    a.add_argument("sku", nargs="*"); a.set_defaults(fn=cmd_listing_generate)
    a = ls.add_parser("approve", help="最新の下書きを承認")
    a.add_argument("sku"); a.add_argument("--by", required=True); a.set_defaults(fn=cmd_listing_approve)
    a = ls.add_parser("reject", help="最新の下書きを差し戻す")
    a.add_argument("sku"); a.add_argument("--by", required=True); a.add_argument("--reason", required=True)
    a.set_defaults(fn=cmd_listing_reject)

    au = sub.add_parser("audit", help="監査ログ").add_subparsers(dest="sub", required=True)
    a = au.add_parser("show", help="注文の処理履歴"); a.add_argument("order_id"); a.set_defaults(fn=cmd_audit_show)

    sk = sub.add_parser("sku", help="SKU対応表").add_subparsers(dest="sub", required=True)
    sk.add_parser("validate", help="SKU対応表の書式チェック").set_defaults(fn=cmd_sku_validate)
    return p


def main(argv: list[str] | None = None) -> int:
    setup_logging()
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except AlreadyRunning as e:
        print(f"中止: {e}", file=sys.stderr)
        return 2
    except (ConfigError, KeyError, ValueError) as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
