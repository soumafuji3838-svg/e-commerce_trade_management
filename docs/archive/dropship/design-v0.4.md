# 設計書：Amazonドロップシッピング 注文処理自動化システム

- 版：v0.4（配送対象外地域を反映）
- 作成日：2026-12-07
- 前提資料：`docs/phase1-tasks.md`（決定事項）、`docs/requirements-listing.md`（出品文言の生成）、運営文書セット_2026-12-07.pdf

---

## 0. 公式情報の確認結果（2026-12-07時点）

フェーズ1の「D. 公式情報の確認」を調べた結果。**設計に大きく影響したもの**から順に並べる。
「確度」が「要再確認」のものは、実装前またはセラーセントラルで最終確認する。

| # | 項目 | 確認結果 | 設計への反映 | 確度 |
|---|---|---|---|---|
| 1 | Orders API のバージョン | 新しい **Orders API v2026-01-01** が公開済み。v0（getOrders など）は非推奨で、**2027-03-27 までに移行が必要** | 開業（2027-01-01）直後に移行期限が来るため、**最初から v2026-01-01 で実装**する。v0 は使わない。注文一覧は `searchOrders`、明細込みの取得は `getOrder` | 公式 |
| 2 | 住所など個人情報（PII）の取得 | v0 では Restricted Data Token（RDT）が必要だったが、**v2026-01-01 では RDT 不要。必要なロールが付与されていれば取得できる**。対象は出品者出荷（FBM）の注文 | RDT 取得処理は作らない。ロール未承認のときは住所が返らない前提で「住所なしモード」を実装する | 公式 |
| 3 | 必要なロール | 「Direct-to-Consumer Delivery (Restricted)」。ページにより「Direct-to-Consumer Shipping (Restricted)」とも表記（同一のロールと見られる） | 申請時に開発者プロファイル上の正式名で選ぶ | 要再確認 |
| 4 | PII の保存期間 | **注文の配達後30日以内に削除**。法令で必要な場合のみ、その目的に限って長く保存できる（オフラインの保管が推奨）。PII 以外は最大18か月、セキュリティログは12か月以上保存 | PII 自動削除ジョブ（配達完了＋30日。配達日が取れない場合は出荷日＋30日＋余裕日数）。監査ログは PII を含めない形で12か月以上保存 | 公式 |
| 5 | 出荷通知 | v0 の `confirmShipment`（配送業者・追跡番号を送る）は存在。v2026-01-01 での扱いは移行ガイドからは確認できず | Amazon クライアントの `confirm_shipment()` を抽象化し、実装はフェーズ3の手順5の直前に最新リファレンスで決める | **要再確認** |
| 6 | 日本の配送業者コード | 日本マーケットプレイスでは **CarrierCode が必須**。一覧にない業者は `Other`＋業者名 | 佐川急便の正式コードを実装前に確認し、設定ファイルで持つ | 要再確認 |
| 7 | 在庫数の更新 | Listings Items API の `patchListingsItem`。既定のレート制限は 5回/秒程度（ページにより差あり） | 在庫0化・再開は `patchListingsItem` で行う。20商品なら制限に余裕あり | 公式（数値は要再確認） |
| 8 | ドロップシッピングポリシー | 自社を販売者として表示する／他社を示す納品書・請求書・外装を出荷前に取り除く／返品は出品者が対応する／違反は出品停止の可能性 | 発注データに「送り主＝SFデリバリー」「同梱物なし」を必ず入れる（ManualAdapter の発注一覧にも表示） | 二次情報（セラーセントラル本文で要再確認） |
| 9 | 商品名の文字数 | Amazon.co.jp では **2026-07-27 から商品名はスペース込み75文字以下**。補足情報は「商品のハイライト」（最大125文字）へ | 出品文言のタイトル生成で75文字チェックを必須にする。超える場合は用途表記を短くした候補を出す | 二次情報（要再確認） |
| 10 | 認証 | LWA（Login with Amazon）のリフレッシュトークン方式 | `.env` に LWA の3値を置く | 公式 |

出典：
- [New: Introducing the Orders API v2026-01-01](https://developer-docs.amazon.com/sp-api/changelog/new-introducing-the-orders-api-v2026-01-01)
- [Orders API Migration Guide](https://developer-docs.amazon.com/sp-api/docs/orders-api-migration-guide)
- [Access Orders PII](https://developer-docs.amazon.com/sp-api/docs/access-orders-pii)
- [Orders API v0 Use Case Guide](https://developer-docs.amazon.com/sp-api/docs/orders-api-v0-use-case-guide)
- [Selling Partner API Roles](https://developer-docs.amazon.com/sp-api/docs/roles-faq)
- [Protect Amazon API Applications with Data Retention and Recovery](https://developer-docs.amazon.com/sp-api/docs/protecting-amazon-api-applications-data-encryption-and-recovery)
- [Key Security Control Guidance](https://developer-docs.amazon.com/sp-api/docs/guidance-to-address-key-security-controls-in-sp-api-integration)
- [Submit shipment confirmation](https://developer-docs.amazon.com/sp-api/docs/submit-shipment-confirmation)
- [CarrierCode value required in shipment confirmations for ... JP marketplaces](https://developer-docs.amazon.com/sp-api/changelog/carriercode-value-required-in-shipment-confirmations-for-br-mx-ca-sg-au-in-jp-marketplaces)
- [Listings Items API Rate Limits](https://developer-docs.amazon.com/sp-api/docs/listings-items-api-rate-limits)
- [SellerSprite：Amazon商品名の最適化（75文字ルール）](https://www.sellersprite.com/jp/blog/amazon-product-title-optimization)
- [Amazon Seller Forums：Drop shipping policy reminder](https://sellercentral.amazon.com/forums/t/drop-shipping-policy-reminder/839620)

---

## 1. 設計方針

1. **安全側に倒す**：判断できないものは必ず「要確認」。ドライランが初期設定。
2. **外部とつながる部分は差し替え式**：Amazon・仕入先・通知先は、インターフェースとモック実装を用意し、本物はあとで差し込む。
3. **事実の置き場所は1か所**：締め時刻・手数料率・直送手数料・事業者名は設定ファイルに1回だけ書く。発注前チェックと出品文言が同じ値を使う。
4. **個人情報は最小限**：住所・氏名は暗号化して保存し、ログ・通知・レポートには出さない。期限が来たら削除する。
5. **小さく始めて伸ばす**：初期は SQLite＋VPS。リポジトリ層を分けておき、将来 PostgreSQL などへ移せるようにする。

### 言語と実行環境
- **Python 3.12**：SP-API のクライアントライブラリ（python-amazon-sp-api）がある、CSV・PDF・日付計算のライブラリが揃っている、読みやすく引き継ぎやすい。
- **VPS ＋ systemd timer**：定期実行が遅れにくい（在庫1時間以内の反映を守れる）、SQLite と暗号化した PII を手元で安全に保管できる。月額1,000円前後。

---

## 2. 全体構成図（データの流れ）

```mermaid
flowchart LR
  subgraph Amazon
    AO[Orders API v2026-01-01]
    AL[Listings Items API]
    AS[出荷通知 API]
  end

  subgraph 人
    OP[運用者]
    CSV1[SKU・商品マスタ CSV]
    CSV2[販売状況・追跡番号 CSV]
  end

  subgraph 本システム
    J1[① 注文取得]
    J2[② SKU対応付け]
    J3[③ 発注前チェック]
    J4[④ 発注アダプター]
    J5[⑤ 追跡番号取り込み]
    J6[⑥ 出荷通知]
    J7[⑦ 日次レポート]
    J8[⑧ 在庫・価格同期]
    J9[⑨ 出品文言の生成]
    DB[(SQLite<br/>PIIは暗号化)]
    AUD[監査ログ]
  end

  subgraph 仕入先
    NS[NETSEA / Drop-カネイシ]
  end

  SL[Slack]

  AO --> J1 --> DB
  CSV1 --> J2
  DB --> J2 --> J3
  J3 -- OK --> J4
  J3 -- NG --> SL
  J4 -- Manual: 発注一覧 --> OP --> NS
  NS -- 追跡番号 --> OP --> CSV2 --> J5 --> DB
  DB --> J6 --> AS
  CSV2 --> J8 --> AL
  CSV1 --> J9 --> OP
  DB --> J7 --> SL
  J1 & J3 & J4 & J5 & J6 & J8 & J9 -.-> AUD
```

### 実行スケジュール（初期値・設定で変更可）

| ジョブ | 間隔 | 備考 |
|---|---|---|
| ① 注文取得 → ② → ③ → ④ | 15分ごと | 1回の実行で「取得→チェック→発注一覧の更新」まで流す |
| ⑤ 追跡番号の取り込み → ⑥ 出荷通知 | 30分ごと | CSV が置かれていれば取り込む |
| 出荷期限アラート | 毎日 9:00 / 15:00 | 期限前日で追跡番号なし → Slack |
| ⑧ 在庫・価格同期 | 1時間ごと | 販売状況 CSV の変更を反映 |
| ⑦ 日次レポート | 毎日 8:00 | 前日分 |
| PII 削除 | 毎日 3:00 | 期限切れの住所・氏名を削除 |
| DB バックアップ | 毎日 3:30 | 7世代保持（バックアップ内の PII も暗号化済み） |
| 死活監視 | 1時間ごと | 直近の正常終了が一定時間ない → Slack |

---

## 3. ディレクトリ構成

```
dropship/
├── pyproject.toml
├── .env.example                 # 認証情報のひな形（値は空）
├── config/
│   ├── settings.yaml            # 閾値・間隔・通知先・ドライラン
│   ├── business.yaml            # 事業者名・締め時刻・出荷日数・休業日
│   ├── shipping_fees.yaml       # 地域別直送手数料・離島の郵便番号
│   └── ng_words.yaml            # 出品文言の禁止表現
├── data/                        # 運用者が編集・投入するファイル（git管理外）
│   ├── sku_master.csv           # SKU対応表＋商品マスタ
│   ├── inbox/                   # 追跡番号CSV・販売状況CSVの投入口
│   ├── outbox/                  # 発注一覧・要確認一覧・出品文言の出力先
│   └── db/app.sqlite3
├── src/dropship/
│   ├── cli.py                   # コマンドの入口（dropship run-orders など）
│   ├── config.py                # 設定の読み込みと検証
│   ├── domain/                  # 業務ルール（外部に依存しない）
│   │   ├── models.py            # Order, OrderItem, Sku, Supplier ... のデータ型
│   │   ├── status.py            # 注文ステータスと遷移ルール
│   │   ├── profit.py            # 利益計算・必要販売価格
│   │   ├── checks.py            # 発注前チェック（1チェック＝1関数）
│   │   ├── deadline.py          # 営業日・締め時刻・出荷期限の計算
│   │   ├── region.py            # 配送先地域の判定（本州等/北海道/沖縄/離島）
│   │   └── listing.py           # 出品文言の生成と表記チェック
│   ├── services/                # 工程ごとの処理（domain と adapters をつなぐ）
│   │   ├── fetch_orders.py      # ①
│   │   ├── map_skus.py          # ②
│   │   ├── precheck.py          # ③
│   │   ├── place_orders.py      # ④
│   │   ├── tracking.py          # ⑤⑥
│   │   ├── alerts.py            # 出荷期限アラート
│   │   ├── report.py            # ⑦
│   │   ├── inventory_sync.py    # ⑧
│   │   ├── listing_service.py   # ⑨
│   │   └── pii_retention.py     # PII 削除
│   ├── adapters/
│   │   ├── amazon/
│   │   │   ├── base.py          # AmazonClient インターフェース
│   │   │   ├── spapi.py         # 本物（SP-API）
│   │   │   └── mock.py          # モック（fixtures を返す）
│   │   ├── suppliers/
│   │   │   ├── base.py          # SupplierAdapter インターフェース
│   │   │   ├── manual.py        # ManualAdapter（初期のデフォルト）
│   │   │   ├── csv_adapter.py   # CsvAdapter
│   │   │   ├── email_adapter.py # EmailAdapter
│   │   │   └── api_adapter.py   # ApiAdapter（インターフェースのみ）
│   │   ├── notify/
│   │   │   ├── base.py
│   │   │   ├── slack.py
│   │   │   └── console.py       # ドライラン・テスト用
│   │   └── pdf/delivery_note.py # 自社名義の納品書（初期はOFF）
│   ├── repository/
│   │   ├── base.py              # リポジトリのインターフェース
│   │   └── sqlite.py            # SQLite 実装（マイグレーション含む）
│   ├── infra/
│   │   ├── retry.py             # 指数バックオフ・レート制限
│   │   ├── lock.py              # 二重起動の防止
│   │   ├── crypto.py            # PII の暗号化
│   │   ├── masking.py           # ログ用マスク
│   │   └── logging.py           # 構造化ログ（PII マスク済み）
│   └── audit.py                 # 監査ログの記録
├── tests/
│   ├── fixtures/                # サンプル注文・SKU表・CSV
│   ├── unit/
│   └── integration/
├── deploy/systemd/              # *.service / *.timer
└── docs/
```

### 主要モジュールの責務

| 層 | 責務 | 依存してよいもの |
|---|---|---|
| `domain` | 業務ルールだけを書く。利益計算・チェック・ステータス遷移・期限計算・文言生成。**外部APIもDBも知らない** | なし |
| `services` | 工程ごとの手順。データを読み、domain で判断し、adapters で外部へ書き、repository に保存し、監査ログを残す | domain, adapters（インターフェース）, repository |
| `adapters` | 外部との通信。Amazon・仕入先・Slack・PDF。ドライラン時は書き込み系を実行しない | infra |
| `repository` | 保存と読み出し。SQL はここだけ | infra |
| `infra` | リトライ・ロック・暗号化・マスク・ログ | なし |

---

## 4. データモデル

### 4.1 テーブル一覧

```mermaid
erDiagram
  suppliers ||--o{ skus : "供給する"
  orders ||--|{ order_items : "含む"
  orders ||--o| order_pii : "個人情報（暗号化）"
  skus ||--o{ order_items : "対応する"
  orders ||--o{ check_results : "判定"
  orders ||--o{ purchase_orders : "発注"
  purchase_orders ||--o{ shipments : "出荷"
  skus ||--o{ supplier_snapshots : "販売状況・価格"
  skus ||--o{ listing_drafts : "出品文言"
  orders ||--o{ audit_logs : "記録"
```

### 4.2 各テーブルの主な列

**suppliers（仕入先）**
| 列 | 説明 |
|---|---|
| id | 例：`kaneishi` |
| name | 仕入先名（Amazon・購入者には出さない） |
| order_method | manual / csv / email / api |
| cutoff_time | 当日処理の締め時刻（例：12:00） |
| lead_days | 発注から出荷までの営業日数（例：1） |
| holidays | 休業日（カレンダー） |
| stock_mode | `quantity`（在庫数あり）/ `status_only`（販売状況のみ。カネイシ） |
| stock_max_age_hours | 在庫・販売状況の鮮度の上限（status_only は 168時間＝7日） |
| fee_table_id | 直送手数料表（shipping_fees.yaml のキー） |

**skus（SKU対応表＋商品マスタ）** — `data/sku_master.csv` から読み込む。CSV が正本。
| 列 | 説明 |
|---|---|
| sku / asin | Amazon 側のキー |
| supplier_id / supplier_item_code | 仕入先と仕入先品番 |
| units_per_set | セットの個数（原価計算に使う） |
| wholesale_price_incl_tax | 1個あたりの卸価格（税込） |
| referral_fee_rate | 手数料率（空欄なら既定15%） |
| sale_price | 現在の Amazon 販売価格 |
| active | 出品中かどうか |
| 出品文言用の列 | brand_series, product_name, set_pattern, set_items, usage_title, usage_text, material, size, content, origin, color, how_to_use, spec_source, image_reuse_allowed（`requirements-listing.md` 2章） |

**orders（注文）**
| 列 | 説明 |
|---|---|
| amazon_order_id | **一意キー**（冪等性の要） |
| status | 内部ステータス（5章） |
| amazon_status | Amazon 側の状態（Pending / Unshipped / Shipped / Canceled など） |
| purchased_at / ship_by / deliver_by | 注文日時・出荷期限・配達期限 |
| order_total_incl_tax / shipping_charged | 注文金額・購入者が払った送料 |
| region | 本州等 / 北海道 / 沖縄 / 離島 / 不明 |
| buyer_hash / address_hash | 連続注文の判定用ハッシュ（**元の値は持たない**） |
| pii_status | none（ロール未承認）/ stored / purged |
| version | 楽観ロック用 |

**order_pii（個人情報・暗号化）**
| 列 | 説明 |
|---|---|
| amazon_order_id | |
| encrypted_payload | 氏名・住所・電話番号を暗号化して1列に |
| purge_after | 削除予定日時（配達完了＋30日） |

**order_items（注文明細）**：amazon_order_id, order_item_id, sku, asin, quantity, item_price, item_tax

**check_results（判定結果）**：amazon_order_id, run_id, check_name, passed, reason, values_json（判定に使った数値。PII なし）, created_at

**purchase_orders（発注）**
| 列 | 説明 |
|---|---|
| id | 発注ID |
| amazon_order_id / supplier_id | |
| idempotency_key | `{amazon_order_id}:{supplier_id}` **一意**（二重発注防止） |
| method | manual / csv / email / api |
| status | prepared（発注一覧に出した）/ placed（発注済）/ failed / cancelled |
| placed_at / placed_by | 発注日時と実行者（Manual は人の名前） |
| supplier_ref | 仕入先側の注文番号 |
| ship_from_name | 送り主名（常に `business.yaml` の屋号） |
| no_inserts | 同梱物なし指示（常に true） |

**shipments（出荷）**
| 列 | 説明 |
|---|---|
| purchase_order_id | |
| carrier_code / carrier_name | 例：佐川急便 |
| tracking_number | |
| shipped_at | |
| amazon_confirmed_at | 出荷通知が成功した日時。**値があれば再送しない**（二重通知防止） |
| confirm_attempts / last_error | |
| 一意制約 | (purchase_order_id, tracking_number) |

**supplier_snapshots（販売状況・価格のスナップショット）**：sku, observed_at, source（csv / api / manual）, sale_status（販売中 / 要確認 / 販売終了）, quantity（status_only なら空）, wholesale_price_incl_tax

**listing_drafts（出品文言の下書き）**：sku, version, title, bullets_json, description, computed_price, check_report_json, status（下書き / 承認済 / 差し戻し / 反映済）, approved_by, approved_at

**audit_logs（監査ログ）**
| 列 | 説明 |
|---|---|
| id / at | |
| run_id | 1回の実行単位 |
| actor | system / 人の名前 |
| entity / entity_id | 例：order / 503-xxxx |
| action | fetched / checked / status_changed / po_prepared / po_placed / tracking_imported / ship_confirmed / listing_approved / pii_purged ... |
| from_status / to_status | |
| detail_json | 判断の理由と数値（**PII は入れない**） |
| dry_run | ドライランでの記録か |

監査ログは追記のみ（更新・削除しない）。PII 削除後も残る。保存は最低12か月。

---

## 5. 注文のステータス遷移

```mermaid
stateDiagram-v2
  [*] --> FETCHED: ① 取得
  FETCHED --> WAITING_PAYMENT: Amazon側がPending
  WAITING_PAYMENT --> FETCHED: Unshippedになった
  FETCHED --> NEEDS_REVIEW: ② SKU対応なし
  FETCHED --> CHECKED_OK: ③ 全チェックOK
  FETCHED --> NEEDS_REVIEW: ③ 1つでもNG

  NEEDS_REVIEW --> CHECKED_OK: 人が承認
  NEEDS_REVIEW --> CANCELLED: 人がキャンセル判断

  CHECKED_OK --> AWAITING_MANUAL_ORDER: ④ Manual：発注一覧に掲載
  CHECKED_OK --> ORDERED: ④ CSV/メール/API で発注成功
  CHECKED_OK --> NEEDS_REVIEW: ④ 発注失敗
  AWAITING_MANUAL_ORDER --> ORDERED: 人が発注完了を記録

  ORDERED --> SHIPPED: ⑤ 追跡番号を取り込み
  ORDERED --> NEEDS_REVIEW: 仕入先から欠品・出荷不可の連絡

  SHIPPED --> SHIP_CONFIRMED: ⑥ Amazonへ出荷通知 成功
  SHIPPED --> NEEDS_REVIEW: ⑥ 通知が繰り返し失敗

  SHIP_CONFIRMED --> COMPLETED: 配達完了＋PII削除

  FETCHED --> CANCELLED: Amazon側でキャンセル
  CHECKED_OK --> CANCELLED: Amazon側でキャンセル
  AWAITING_MANUAL_ORDER --> CANCELLED: Amazon側でキャンセル
  ORDERED --> CANCEL_AFTER_ORDER: Amazon側でキャンセル（発注済）
  CANCEL_AFTER_ORDER --> CANCELLED: 人が仕入先対応を完了
  COMPLETED --> [*]
  CANCELLED --> [*]
```

| 内部ステータス | 日本語表示 | 意味 |
|---|---|---|
| FETCHED | 取得済 | 保存した。まだ判定していない |
| WAITING_PAYMENT | 支払待ち | Amazon 側が Pending。何もしない |
| NEEDS_REVIEW | 要確認 | 人の判断が必要。理由は check_results にある |
| CHECKED_OK | チェック済 | 自動発注してよい |
| AWAITING_MANUAL_ORDER | 発注待ち（手動） | 発注一覧に出した。人が仕入先サイトで発注する |
| ORDERED | 発注済 | 仕入先に発注した |
| SHIPPED | 出荷済 | 追跡番号を受け取った |
| SHIP_CONFIRMED | 通知済 | Amazon に出荷通知した |
| COMPLETED | 完了 | 配達完了・PII 削除済み |
| CANCEL_AFTER_ORDER | 発注後キャンセル | 仕入先への連絡・受取拒否などが必要（要確認扱いで通知） |
| CANCELLED | キャンセル | 終了 |

- 遷移は `domain/status.py` の表に書かれたものだけ許可する。表にない遷移はエラーにして要確認へ。
- すべての遷移を監査ログに記録する。

---

## 6. 工程ごとの処理

### ① 注文取得
- `searchOrders`（v2026-01-01）で、**前回取得時刻 − 重なり幅（既定30分）** 以降に更新された FBM 注文を取得する。取りこぼしを防ぐために重ねて取り、重複は②の手前で吸収する。
- `amazon_order_id` で UPSERT。新規なら FETCHED、既存なら `amazon_status` と期限だけ更新（内部ステータスは戻さない）。
- Amazon 側がキャンセルになった注文は、現在の内部ステータスに応じて CANCELLED か CANCEL_AFTER_ORDER へ。
- **住所なしモード**（ロール未承認）：住所が返らない。地域・連続注文の判定ができないため、これらのチェックは「判定不能」としてNGにせず、**発注一覧に「セラーセントラルで住所を確認」と表示**する。地域の追加手数料は、人が発注時に地域を入力して再判定する。
- 住所を取得できた場合は、地域判定とハッシュ作成を済ませてから、暗号化して `order_pii` に保存する。

### ② SKU 対応付け
- `sku_master.csv` を読み込んで検証する（必須列・数値・重複 SKU）。エラーなら**前回の正常版を使い続け**、Slack に通知する。
- 注文明細の SKU が表にない → NEEDS_REVIEW（理由：対応表にないSKU）。

### ③ 発注前チェック
各チェックは「OK / NG＋理由＋判定に使った値」を返す。1つでもNGなら NEEDS_REVIEW。

| チェック | 内容 | 初期値 |
|---|---|---|
| 対象範囲 | 数量1・SKU1種・仕入先1社 | ON |
| 在庫鮮度 | quantity 型：在庫 ≧ 1 かつ取得から X 時間以内 ／ status_only 型：販売状況が「販売中」かつ最終確認から **7日以内** | 鮮度 2時間 / 7日 |
| 利益 | `(販売価格＋受取送料 − 原価×個数 − 地域別直送手数料 − 手数料 − 返品引当) ÷ 販売価格 ≧ 閾値`（すべて税込） | 閾値20%・手数料15%・返品引当0%（7章1の決定） |
| 出荷期限 | 今の時刻と締め時刻・仕入先の休業日・日本の祝日から「仕入先の出荷予定日」を計算し、Amazon の出荷期限以内か | 12:00締め・+1営業日 |
| 高額注文 | 注文合計 ≦ 上限 | 20,000円 |
| 連続注文 | 同一 buyer_hash / address_hash で、注文日時の**前後**72時間に3件以上 → NG（該当する注文はすべて要確認） | 72時間・3件 |
| 配送地域 | **北海道・沖縄・離島は配送対象外 → NG**（設定 `shipping.excluded_regions`）。地域「不明」→ NG（住所なしモードを除く。発注一覧に「対象外の地域なら発注しない」と表示） | 北海道・沖縄・離島 |
| 出品状態 | SKU が active でない、仕入先が販売終了 → NG | |
| 特殊な注文 | ギフト指定・配送日時指定など → NG | |

- 利益の閾値を「注文ごとの判定」でも割った場合は、⑧の価格見直し候補にも載せる。
- 返品引当は注文時チェックでは0%（7章1の決定）。運営文書の式（÷0.65）で付けた価格は、本州等への注文でちょうど利益率20%になる。

### ④ 仕入先への発注（アダプター方式）

```python
class SupplierAdapter(Protocol):
    def prepare(self, po: PurchaseOrder, order: OrderView) -> PreparedOrder: ...
    def place(self, prepared: PreparedOrder, dry_run: bool) -> PlaceResult: ...
    def cancel(self, po: PurchaseOrder, dry_run: bool) -> CancelResult: ...
```

- `OrderView` は発注に必要な項目だけ。住所はアダプターの中でだけ復号する。
- 発注データには常に次を含める：**送り主＝SFデリバリー（business.yaml から）**、**仕入先の納品書・請求書・価格表・販促物を同梱しない指示**、自社名義の納品書（設定ONのときのみ）。
- 二重発注防止：`purchase_orders.idempotency_key` に一意制約。すでに prepared / placed があれば何もしない。
- **ManualAdapter（初期のデフォルト）**
  - `data/outbox/manual_orders.csv`（＋通知に件数と一覧の場所）に、発注待ちを一覧で出す：注文ID、出荷期限、出荷予定日、仕入先品番と数量、地域、送り主名、同梱物なし指示、住所の確認方法。**一覧には個人情報を書かない**。
  - 住所は `dropship po address <注文ID> --by <名前>` で画面にだけ表示する（閲覧したことを監査ログに残す）。住所なしモードではセラーセントラルで確認する。
  - SKUの `supplier_item_code` は「品番」または「品番A:1|品番B:1」（1セットの内訳）で書く。
  - 人が NETSEA で発注したら、`dropship po mark-placed <注文ID> --ref <仕入先注文番号>` で記録する（CSV にまとめて書き込んで取り込むこともできる）。
- CsvAdapter / EmailAdapter：仕入先ごとのテンプレートで CSV・メールを作る。送信はドライランでは行わず、`outbox/` に保存だけする。
- ApiAdapter：インターフェースのみ。

> **成功基準との関係**：最初の仕入先（NETSEA 経由の Drop-カネイシ）はサイトでの発注になるため、発注そのものは人の作業が残る。「受注から発注まで人を介さない」は、CSV・メール・API で発注できる仕入先から達成される。カネイシについても、受注の取得・判定・発注一覧の作成までは自動になる。

### ⑤ 追跡番号の取り込み
- 取り込み口：`data/inbox/tracking_*.csv`（注文ID, 配送業者, 追跡番号, 出荷日）とコマンドでの手入力。将来はメール・API。
- 検証：配送業者が設定の一覧にあるか、追跡番号の形式（佐川急便は数字12桁 など。設定で持つ）。NG なら要確認。
- 取り込んだら ORDERED → SHIPPED。

### ⑥ Amazon への出荷通知
- `shipments.amazon_confirmed_at` が空のものだけ送る。成功したら日時を記録し、二度と送らない。
- 失敗はリトライ（8章）。繰り返し失敗したら NEEDS_REVIEW＋Slack。
- **Orders API v0 の confirmShipment を使う**（2026-12時点の廃止予定一覧に含まれていない。v2026-01-01 に代替は見当たらない）。
- 日本の CarrierCode は、セラーセントラルのヘルプ「フィードで複数の出荷を確認する」の一覧で確認して `config/carriers.yaml` に入れる。**未設定（TODO_VERIFY）の間は本番送信を止める**。

### 出荷期限アラート
- 出荷期限の**前日**になっても SHIPPED になっていない注文 → Slack に「注文ID・出荷期限・現在のステータス・仕入先」を通知。
- 当日の朝にもう一度、期限切れ直前は強調して通知。

### ⑦ 日次レポート（Slack）
- 受注件数、売上、推定利益と利益率（広告費は設定した月額を日割りで差し引いた値も表示）、要確認の件数と内訳、発送遅延（期限超過・期限が近い注文）、エラー件数、ドライランかどうか。
- 個人情報は含めない。

### ⑧ 在庫・価格の同期
- 入力：`data/inbox/supplier_status_*.csv`（SKU, 販売状況, 卸価格, 確認日）。カネイシのように在庫数がない仕入先は、運用者が週1回（＋受注時）NETSEA で確認した結果を入れる。在庫数を提供する仕入先は quantity で取り込む。
- 販売終了・要確認・鮮度切れ → Amazon の在庫を0にする（`patchListingsItem`）。販売中に戻れば、設定した在庫数（既定3）に戻す。
- 卸価格が変わったら利益を再計算し、閾値を下回ったら設定に従って「出品停止（在庫0）」か「通知のみ」。初期値は**通知のみ**（PDFの順序：値上げ → セット変更 → 停止 を人が判断するため）。
- 出品停止・再開はすべて監査ログに残し、Slack に通知する。

### ⑨ 出品文言の生成
- 詳細は `docs/requirements-listing.md`。
- 追加：タイトルは**75文字以下**を必須チェックにする（0章#9）。PDFの記入例（Nicott 3種セット）は73文字で、ぎりぎり収まる。
- コマンド：`dropship listing generate --sku ...` → `outbox/listings/` に確認用 CSV とテキストを出力。`dropship listing approve <sku> --by <名前>` で承認。

### PII の削除
- 毎日、`purge_after` を過ぎた `order_pii` を削除し、`orders.pii_status = purged` にする。
- 配達日が取れない注文は「出荷日＋配達予定日数＋30日」を期限にする（安全側）。
- 削除は監査ログに記録する（どの注文のPIIを、いつ消したか。中身は記録しない）。

---

## 7. 未確定事項（フェーズ3に入る前に決めたい）

1. ~~販売価格の式と利益チェックの食い違い~~ → **(b) で決定（2026-12-07）**：販売価格の式は運営文書のまま `(卸価格×個数＋直送手数料) ÷ 0.65`。注文時の利益チェックでは返品引当を **0%** とする。日次レポートの推定利益にだけ、参考値として返品引当3%を差し引いた値も併記する（設定 `report_return_reserve_rate`）。
2. **出荷通知の API**（0章#5）と**佐川急便の CarrierCode**（0章#6）：フェーズ3の手順5の前に、こちらで最新のリファレンスを確認する。
3. **商品名75文字ルール**：二次情報のため、セラーセントラルの「商品名の要件」を確認していただきたい。
4. ~~北海道宛ての注文は既定で要確認になる~~：運営文書の式（本州等の手数料693円で価格設定）だと、北海道宛て（990円）の利益率は約15%（例：5,690円の商品で14.9%）となり、下限20%を下回る。→ (b) で一度決定したが、**同日、北海道・沖縄・離島を配送対象外にする方針に変更**（`shipping.excluded_regions`）。地域別の利益率下限の仕組みは残すが、設定は空にした。
5. **離島の判定は郵便番号リスト頼み**：`config/shipping_fees.yaml` の `remote_island_postal_prefixes` が空のままだと、離島への注文を本州等として扱ってしまう。Amazonの配送設定で離島を対象外にしたうえで、仕入先の離島リストを入れておく。

---

## 8. 共通の仕組み

### 冪等性
| 操作 | 二重実行を防ぐ仕組み |
|---|---|
| 注文の保存 | `amazon_order_id` の一意制約＋UPSERT |
| 発注 | `purchase_orders.idempotency_key` の一意制約。prepared / placed があれば何もしない |
| 出荷通知 | `amazon_confirmed_at` があれば送らない。送信前に「送信中」を記録し、結果が不明な場合は Amazon 側の注文状態を確認してから再送を判断 |
| 在庫更新 | 「最後に送った在庫数」を記録し、同じ値なら送らない |
| 二重起動 | ジョブごとのロックファイル（`infra/lock.py`） |

### ドライラン
- `settings.yaml` の `dry_run: true` が初期値。コマンドの `--dry-run / --no-dry-run` で上書きできる。
- ドライラン中は Amazon・仕入先への**書き込みを一切しない**（出荷通知・在庫更新・メール送信・API 発注）。読み取り（注文取得）は行う。
- **ドライラン中は別のDBファイル（`data/db/app.dryrun.sqlite3`）を使う**。判定・ステータス遷移・発注一覧の作成までは本番と同じように動かし、本番DBには一切触れない。出力ファイルには `DRYRUN_` を付ける。
- 本番への切り替えは `go-live-checklist.md` を満たしてから。

### エラー処理
- 注文1件ごとに try/except で囲み、失敗したらその注文だけ NEEDS_REVIEW にして次へ進む。
- 失敗は Slack に「注文ID・工程・エラー種別」で通知する（PII なし）。
- 設定ファイルや認証の失敗など全体に関わるエラーは、ジョブを止めて即通知する。

### リトライ
- 対象：HTTP 429（レート制限）、5xx、タイムアウト、接続エラー。
- 指数バックオフ＋ゆらぎ（例：1s, 2s, 4s, 8s, 16s、最大5回）。429 で `Retry-After` やレート制限ヘッダーがあれば従う。
- API ごとにトークンバケットで送信間隔を制御する（レートは設定で持ち、公式の値に合わせる）。
- 4xx（429以外）はリトライしない。

### 監査ログ
- 「どの注文を・いつ・どう判断し・何をしたか」を `audit_logs` に追記する。判断の理由と数値（利益率、期限、閾値）も残す。
- `dropship audit show <注文ID>` で時系列に表示する。

### 機密情報・個人情報
- `.env`：`LWA_CLIENT_ID`、`LWA_CLIENT_SECRET`、`LWA_REFRESH_TOKEN`、`SPAPI_MARKETPLACE_ID`（日本）、`SLACK_WEBHOOK_URL`、`PII_ENCRYPTION_KEY`、仕入先のメール送信設定など。`.env.example` は値を空にして同梱する。
- ログ出力の前に、マスク処理を通す（氏名・住所・電話・メールらしき文字列を `***` に）。ログ・通知・レポート・監査ログのどれにも PII を書かない。
- PII は暗号化（例：Fernet）して保存。鍵は `.env`。DB ファイルとバックアップは VPS 上で権限を絞る。
- 事業者情報（屋号・所在地・連絡先）は `business.yaml` に置き、リポジトリには例の値だけを入れる。

### 設定ファイルの例（`config/settings.yaml`）
```yaml
dry_run: true
profit:
  min_margin_rate: 0.20
  default_referral_fee_rate: 0.15
  return_reserve_rate: 0.0          # 注文時チェック用（7章1の決定）
  report_return_reserve_rate: 0.03  # 日次レポートの参考値
  price_rounding: ceil_10
review:
  max_order_total_jpy: 20000
  repeat_window_hours: 72
  repeat_max_orders: 3
  auto_scope: single_item_single_supplier
inventory:
  default_listing_quantity: 3
  on_margin_breach: notify      # notify | pause_listing
schedules:
  fetch_orders_minutes: 15
  tracking_minutes: 30
  inventory_sync_minutes: 60
notify:
  channel: slack
pii:
  retention_days_after_delivery: 30
```

---

## 9. フェーズ3の実装順とテスト方針

| 順 | 内容 | 外部接続 | 主なテスト |
|---|---|---|---|
| 1 | 設定読み込み・SKU表の検証・利益計算・必要販売価格・地域判定・営業日計算 | なし | 利益の境界値、地域別手数料、締め時刻前後、祝日・休業日 |
| 2 | リポジトリ（SQLite）・監査ログ・注文取得（モック） | モック | 冪等な保存、重複取得、キャンセルの反映 |
| 3 | 発注前チェック・ステータス遷移 | なし | 各チェックのOK/NG、許可されない遷移 |
| 4 | ManualAdapter・CsvAdapter・発注一覧 | なし | 二重発注防止、送り主名・同梱物なし指示が必ず入る |
| 5 | 追跡番号の取り込み・出荷通知（モック→サンドボックス） | モック | 二重通知防止、不正な追跡番号、リトライ |
| 6 | 在庫・価格同期 | モック | 販売終了→在庫0、利益割れ→通知 |
| 7 | Slack 通知・日次レポート・期限アラート・PII 削除 | モック | PII がどこにも出ないこと |
| 8 | 出品文言の生成 | なし | 禁止表現、75文字、スペック空欄で停止、価格計算 |

- コミットは手順ごとに小さく分け、目的をメッセージに書く。
- サンプルデータは `tests/fixtures/`（架空の注文・住所を使う）。
