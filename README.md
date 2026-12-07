# Amazon ドロップシッピング 注文処理システム（SFデリバリー）

Amazon.co.jp の出品者出荷（FBM）の注文を自動で取り込み、チェックして、仕入先への発注・出荷通知・在庫の反映・日次レポートまでを行うシステムです。

> このマニュアルは、プログラムを書かない方が運用できるように書いています。
> 黒い枠の中の文字は、サーバーの画面（ターミナル）にそのまま打ち込むコマンドです。

---

## 目次

1. [このシステムでできること・できないこと](#1-このシステムでできることできないこと)
2. [1日の流れ](#2-1日の流れ)
3. [セットアップ手順（最初の1回だけ）](#3-セットアップ手順最初の1回だけ)
4. [新しい商品・仕入先の追加方法](#4-新しい商品仕入先の追加方法)
5. [毎日の運用](#5-毎日の運用)
6. [「要確認」の注文の見方と対応手順](#6-要確認の注文の見方と対応手順)
7. [よくあるエラーと対処法](#7-よくあるエラーと対処法)
8. [コマンド一覧](#8-コマンド一覧)
9. [ファイルの置き場所](#9-ファイルの置き場所)
10. [開発者向けの情報](#10-開発者向けの情報)

---

## 1. このシステムでできること・できないこと

### できること（自動）

| 内容 | 頻度 |
|---|---|
| Amazon から新しい注文を取り込む | 15分ごと |
| 注文をチェックし、問題がなければ発注に進める | 15分ごと |
| 問題がある注文を「要確認」にして Slack に通知する（**勝手に発注しない**） | 15分ごと |
| 仕入先への発注一覧を作る | 15分ごと |
| 追跡番号を取り込み、Amazon に出荷通知を送る | 30分ごと |
| 仕入先の販売状況を Amazon の在庫数に反映する（販売終了なら在庫0） | 1時間ごと |
| 出荷期限が近いのに追跡番号がない注文を知らせる | 毎日 9時・15時 |
| 日次レポート（受注・売上・利益・遅延）を Slack に送る | 毎日 8時 |
| 購入者の住所・氏名を保存期間後に削除する、データをバックアップする | 毎日 3時 |
| 出品文言（タイトル・箇条書き・商品説明・価格）の下書きを作る | 必要なとき |

### 人がやること

- **仕入先サイト（NETSEA）での発注**：Drop-カネイシはサイトでの発注になるため、システムが作った一覧を見て発注します。
- **「要確認」になった注文の判断**
- **仕入先の販売状況の確認**（週1回＋注文があったとき）と、その結果の入力
- **追跡番号の入力**（仕入先のサイトで確認したもの）
- **出品文言の確認と承認**、セラーセントラルへの貼り付け
- **返品・返金・問い合わせ対応**（システムの対象外）

### 「ドライラン」について

**ドライラン**は、Amazon や仕入先に一切書き込まずに、動きだけを確かめるモードです。**最初はドライランになっています。**

- ドライラン中は、出荷通知や在庫数の変更を Amazon に送りません。
- ドライラン中のデータは本番とは別のファイルに保存されます。
- 出力されるファイル名の頭に `DRYRUN_` が付き、通知には `[ドライラン]` と付きます。
- 本番に切り替えるのは、[本番切り替え前チェックリスト](docs/go-live-checklist.md) をすべて満たしてからです。

---

## 2. 1日の流れ

```
 8:00  Slack に日次レポートが届く
        └ 要確認・期限切れがあれば、まずそれを片付ける（6章）

 9:00  出荷期限アラート（期限が近い注文があれば届く）

午前中  ① Slack の「仕入先サイトでの発注が◯件増えました」を見る
       ② 発注一覧を開き、NETSEA で発注する（12時までに）
       ③ 発注したら「発注完了」を記録する

随時    仕入先から追跡番号が出たら入力する → 30分以内に Amazon へ出荷通知

15:00  出荷期限アラート（2回目）

週1回   出品中の全商品の販売状況を NETSEA で確認し、販売状況CSVで入力する
```

---

## 3. セットアップ手順（最初の1回だけ）

時間がかかるのは 3-1（Amazon の審査）です。先に申請しておき、待つ間に残りを進めてください。

### 3-1. SP-API アプリの登録と認証情報の取得

SP-API は、プログラムから Amazon の注文や在庫を扱うための仕組みです。

> セラーセントラルの画面の名前や場所は、Amazon 側の変更で変わることがあります。見つからない場合は、セラーセントラルのヘルプで「SP-API」「アプリの開発」と検索してください。

1. **開発者として登録する**
   1. セラーセントラルにログインします。
   2. メニューの「アプリとサービス」→「アプリの開発」を開きます。
   3. 「開発者プロファイル」の登録を始めます。
   4. 自分の会社だけで使うアプリ（非公開アプリ／private app）として申請します。
   5. 使う機能（ロール）として、次を選びます。
      - 注文の取得・出荷通知に関するもの
      - 在庫・出品の更新に関するもの
      - **Direct-to-Consumer Delivery（制限付き）**：購入者の配送先住所の取得に必要です
   6. データの保管方法などの質問に答えて送信します。審査には時間がかかることがあります。

2. **アプリを作る（承認後）**
   1. 「アプリの開発」で「新しいアプリクライアントを追加」を選びます。
   2. API の種類は「SP-API」、ロールは承認されたものを選びます。
   3. 作成後、「LWA 認証情報」の「表示」を押すと、**クライアントID** と **クライアントシークレット** が出ます。

3. **リフレッシュトークンを取る**
   1. 作ったアプリの「承認」（Authorize app）を押します。
   2. 表示された **リフレッシュトークン** を控えます。

4. **出品者ID（マーチャントID）を控える**
   - セラーセントラルの「設定」→「出品用アカウント情報」にあります。

5. 控えた値は、次の 3-4 で `.env` に書きます。**チャット・メール・git には絶対に貼らないでください。**

> **Direct-to-Consumer Delivery が未承認の間は**、システムは購入者の住所を取得できません（「住所なしモード」）。この間は、発注のときにセラーセントラルの注文詳細で住所を確認して入力します。それ以外の処理は自動で動きます。

### 3-2. サーバー（VPS）の準備

月1,000円前後の小さな VPS（Ubuntu）で十分です。

1. VPS を契約し、Ubuntu を入れます。
2. サーバーのタイムゾーンを日本時間にします。

   ```bash
   sudo timedatectl set-timezone Asia/Tokyo
   ```

3. 専用のユーザーを作ります。

   ```bash
   sudo useradd --system --create-home --home-dir /opt/dropship dropship
   ```

4. Python と git を入れます（Python は 3.12 以上）。

   ```bash
   sudo apt-get update && sudo apt-get install -y python3 python3-venv git
   ```

### 3-3. システムのインストール

1. プログラムをダウンロードします。

   ```bash
   sudo -u dropship git clone https://github.com/soumafuji3838-svg/e-commerce_trade_management.git /opt/dropship/app
   ```

   > 以降、`/opt/dropship/app` をこのシステムのフォルダとして説明します。別の場所に置く場合は、`deploy/systemd/dropship@.service` の `WorkingDirectory` と `ExecStart` も書き換えてください。

2. 必要な部品を入れます。

   ```bash
   cd /opt/dropship/app && sudo -u dropship python3 -m venv .venv && sudo -u dropship .venv/bin/pip install -e .
   ```

3. 動くか確認します。使えるコマンドの一覧が出れば成功です。

   ```bash
   cd /opt/dropship/app && .venv/bin/dropship --help
   ```

### 3-4. 認証情報（.env）の設定

1. ひな形をコピーします。

   ```bash
   cd /opt/dropship/app && sudo -u dropship cp .env.example .env && sudo chmod 600 .env
   ```

2. 個人情報の暗号化キーを作ります。表示された文字列を控えます。

   ```bash
   /opt/dropship/app/.venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

   > **このキーをなくすと、保存済みの住所が読めなくなります。** パスワード管理ソフトなど、サーバーとは別の安全な場所にも控えてください。

3. `.env` を開いて値を書き込みます。

   ```bash
   sudo -u dropship nano /opt/dropship/app/.env
   ```

   | 項目 | 書く値 |
   |---|---|
   | `LWA_CLIENT_ID` | 3-1 のクライアントID |
   | `LWA_CLIENT_SECRET` | 3-1 のクライアントシークレット |
   | `LWA_REFRESH_TOKEN` | 3-1 のリフレッシュトークン |
   | `SPAPI_SELLER_ID` | 3-1 の出品者ID |
   | `SLACK_WEBHOOK_URL` | Slack の Incoming Webhook の URL（通知先チャンネル用） |
   | `PII_ENCRYPTION_KEY` | 手順2で作ったキー |

   `nano` の保存は `Ctrl + O` → `Enter`、終了は `Ctrl + X` です。

### 3-5. 設定ファイルの準備

設定ファイルはすべて `config/` フォルダにあります。`#` から後ろはメモ（説明書き）です。

1. **事業者情報**：ひな形をコピーして、屋号や送り主名を確認します。

   ```bash
   cd /opt/dropship/app && sudo -u dropship cp config/business.example.yaml config/business.yaml
   ```

   | 項目 | 内容 |
   |---|---|
   | `shop_name` | 店名（商品説明の「当店（◯◯）」に入る） |
   | `ship_from_name` | 仕入先からの発送時の送り主名。**必ず自社名** |
   | `invoice_registration_number` | 適格請求書発行事業者の登録番号（なければ空のまま） |

2. **仕入先**：`config/suppliers.yaml`

   | 項目 | 内容 |
   |---|---|
   | `cutoff_time` | 当日処理の締め時刻（例 `"12:00"`） |
   | `lead_days` | 締め前の注文が何営業日後に出荷されるか（例 `1`） |
   | `holidays` | 仕入先の休業日（年末年始・夏季休業など）。例 `["2026-12-29", "2026-12-30"]` |

   > 休業日を入れ忘れると、出荷期限の計算がずれます。**仕入先のお知らせを見たら、すぐに追加してください。**

3. **配送業者**：`config/carriers.yaml` の `amazon_code`
   - セラーセントラルのヘルプ「フィードで複数の出荷を確認する」に載っている配送業者コードを入れます。
   - `TODO_VERIFY` のままだと、本番で出荷通知を送りません（安全のため）。

4. **離島リスト**：`config/shipping_fees.yaml` の `remote_island_postal_prefixes`
   - 仕入先の離島リストにある郵便番号（先頭の数字）を入れます。例 `["1001", "1002"]`
   - 北海道・沖縄・離島は配送対象外です。セラーセントラルの配送設定でも対象外にしてください。

5. **動作の設定**：`config/settings.yaml`（よく変えるもの）

   | 項目 | 初期値 | 内容 |
   |---|---|---|
   | `dry_run` | `true` | `true` はドライラン、`false` は本番 |
   | `profit.min_margin_rate` | `0.20` | 利益率がこれ未満の注文は要確認 |
   | `review.max_order_total_jpy` | `20000` | これを超える注文は要確認（高額注文） |
   | `review.repeat_max_orders` | `3` | 同じ住所・購入者から72時間以内にこの件数以上で要確認 |
   | `inventory.default_listing_quantity` | `3` | 販売中の商品の Amazon 在庫数 |
   | `inventory.on_margin_breach` | `notify` | 原価が上がり利益率が下限を割ったとき。`notify`（通知のみ）か `pause_listing`（在庫0にする） |
   | `amazon.client` | `mock` | 本物の Amazon につなぐときは `spapi` |
   | `notify.channel` | `console` | Slack に通知するときは `slack` |
   | `report.monthly_ad_cost_jpy` | `0` | 月の広告費（日次レポートで日割りして差し引く） |
   | `shipping.excluded_regions` | 北海道・沖縄・離島 | 配送対象外の地域 |

6. **出品文言のルール**：`config/listing.yaml`（禁止表現・文字数上限・定型文）

### 3-6. SKU対応表を作る

[4章](#4-新しい商品仕入先の追加方法) の手順で `data/sku_master.csv` を作り、次で書式を確認します。

```bash
cd /opt/dropship/app && .venv/bin/dropship sku validate
```

### 3-7. 定期実行を始める

1. 設定ファイルをシステムに登録します。

   ```bash
   sudo cp /opt/dropship/app/deploy/systemd/* /etc/systemd/system/ && sudo systemctl daemon-reload
   ```

2. タイマーを有効にします。

   ```bash
   sudo systemctl enable --now dropship-orders.timer dropship-tracking.timer dropship-inventory.timer dropship-alerts.timer dropship-report.timer dropship-maintenance.timer dropship-health.timer
   ```

3. 次回の実行予定が表示されれば成功です。

   ```bash
   systemctl list-timers 'dropship-*'
   ```

### 3-8. 本番に切り替える

[本番切り替え前チェックリスト](docs/go-live-checklist.md) をすべて確認してから、`config/settings.yaml` の `dry_run` を `false` にします。

---

## 4. 新しい商品・仕入先の追加方法

### 4-1. SKU対応表（`data/sku_master.csv`）とは

Amazon の商品（SKU）と、仕入先の商品（品番）・価格・出品文言の材料を1行ずつ並べた表です。Excel や Google スプレッドシートで編集できます。

- 初めて作るときは `data/sku_master.example.csv` をコピーして `data/sku_master.csv` という名前にしてください。
- Excel で保存するときは **「CSV UTF-8（コンマ区切り）」** を選んでください。
- 1行目の列名は変えないでください。

### 4-2. 列の説明

**注文処理に必要な列（必須）**

| 列名 | 書く内容 | 例 |
|---|---|---|
| `sku` | Amazon の出品者SKU（セラーセントラルと完全に同じ文字） | `NICOTT-KB-3SET` |
| `asin` | Amazon の ASIN | `B0XXXXXXXX` |
| `supplier_id` | 仕入先のID（`config/suppliers.yaml` の名前） | `kaneishi` |
| `supplier_item_code` | 仕入先の品番。セットで中身が違う場合は `品番:個数` を `\|` でつなぐ | `KN-0001` または `KN-1:1\|KN-2:1\|KN-3:1` |
| `units_per_set` | 1セットに入っている個数 | `3` |
| `wholesale_price_incl_tax` | 1個あたりの卸価格（税込・円） | `1000` |
| `referral_fee_rate` | Amazon販売手数料率。空欄なら15% | `0.15` または `15%` |
| `sale_price` | 現在の Amazon 販売価格（税込） | `5690` |
| `active` | 出品中なら `yes`、止めるなら `no` | `yes` |
| `supplier_status` | 仕入先での状態：`販売中` / `要確認` / `販売終了` | `販売中` |

**出品文言の材料の列**（運営文書「2. 出品ページテンプレート」に対応）

| 列名 | 書く内容 | 必須 |
|---|---|---|
| `brand_series` | ブランド・シリーズ名（タイトルの先頭） | ○ |
| `product_name` | 商品名 | ○ |
| `set_pattern` | `same`（同じ商品の複数個）/ `series`（シリーズの組み合わせ）/ `usage`（用途別） | ○ |
| `set_items` | セットの内訳。`商品名:個数` を `\|` でつなぐ（例 `カクちゃん:1\|長さん:1`） | ○ |
| `usage_title` | タイトルに入れる用途（**タイトル全体で75文字以内**） | ○ |
| `usage_text` | 箇条書き1点目・商品説明に使う用途・特長の文 | ○ |
| `usage_detail` | 箇条書き2点目（使い分け）。空欄なら自動で作る | |
| `material` / `size` / `content` / `origin` | 素材 / サイズ / 内容量 / 原産国。**メーカー公表値だけを書く（推測で埋めない）** | ○ |
| `color` | 色 | |
| `how_to_use` | 使用方法。空欄なら商品説明の「使用方法」を省く | |
| `spec_source` | スペックの出典（メーカーサイトのURLと確認日） | ○ |
| `image_reuse_allowed` | 仕入先の画像を使ってよいか：`yes` / `no` / `unknown` | ○ |

### 4-3. 新しい商品を追加する手順

1. NETSEA などで仕入先の商品ページを開き、品番・卸価格・スペック・画像の転載可否を確認します。
2. `data/sku_master.csv` に1行追加します。最初は `active` を `no` にしておきます。
3. 書式を確認します。

   ```bash
   cd /opt/dropship/app && .venv/bin/dropship sku validate
   ```

4. 出品文言と販売価格の下書きを作ります（SKUを指定）。

   ```bash
   cd /opt/dropship/app && .venv/bin/dropship listing generate NICOTT-KB-3SET
   ```

   - ✅ が出たら、`data/outbox/listings/` に下書きができています。
   - ⛔ が出たら、表示された理由（スペック未確認・禁止表現など）を直して、もう一度実行します。
5. 下書きを読み、問題なければ承認します。

   ```bash
   cd /opt/dropship/app && .venv/bin/dropship listing approve NICOTT-KB-3SET --by 自分の名前
   ```

   直したいときは差し戻します。

   ```bash
   cd /opt/dropship/app && .venv/bin/dropship listing reject NICOTT-KB-3SET --by 自分の名前 --reason "用途の文を直す"
   ```

6. セラーセントラルで出品し、承認した文言と価格を貼り付けます。`sale_price` に実際の販売価格を書きます。
7. 販売状況CSVで「販売中」を入力し（5章）、`active` を `yes` にします。

> **販売価格の決め方**：`(卸価格 × 個数 + 直送手数料693円) ÷ 0.65` を10円単位で切り上げた金額です（手数料15%・利益率20%）。`listing generate` が自動で計算します。

### 4-4. 商品の出品を止める

`active` を `no` にします。1時間以内に Amazon の在庫が0になります。

### 4-5. 新しい仕入先を追加する

1. 仕入先に次を確認します（[タスクリスト](docs/phase1-tasks.md) のB章）。
   - 送り主を自社名にできるか
   - 納品書・販促物を同梱しない指定ができるか
   - Amazon での販売が許可されているか
   - 発注方法、締め時刻、休業日、直送手数料
2. `config/suppliers.yaml` に仕入先を追加します（`kaneishi` の書き方をまねてください）。
   - `order_method`：`manual`（サイトで発注）、`csv`（CSVをアップロード）など
   - `stock_mode`：在庫数のデータがあれば `quantity`、販売状況だけなら `status_only`
3. 直送手数料が違う場合は、`config/shipping_fees.yaml` に料金表を追加します。
4. CSV やメールでの発注が必要な場合は、開発者に依頼してください（形式を合わせる作業が必要です）。

---

## 5. 毎日の運用

### 5-1. 朝：日次レポートを見る（8時）

Slack に届く「日次レポート」で、次を確認します。

| 項目 | 見るポイント |
|---|---|
| 受注・売上・推定利益 | いつもと大きく違わないか |
| 要確認（現在） | 0件でなければ 6章の手順で対応 |
| 手動発注待ち（現在） | 0件でなければ 5-2 で発注 |
| 出荷期限切れ（未出荷） | **0件でなければ最優先で対応**（仕入先に確認） |

### 5-2. 仕入先サイトで発注する（12時まで）

1. 発注待ちの一覧を作ります。

   ```bash
   cd /opt/dropship/app && .venv/bin/dropship po list
   ```

   `data/outbox/manual_orders.csv` ができます（Excelで開けます）。

2. 一覧の1行ずつ、NETSEA で発注します。
   - 「仕入先品番と数量」のとおりにカートに入れます。
   - **送り主（ご依頼主）が「SFデリバリー」になっていること**を確認します。
   - 配送先住所は、「住所の確認方法」欄のとおりに確認します。
     - `dropship po address ◯◯` と書いてあれば、次のコマンドで表示します（見たことは記録に残ります）。

       ```bash
       cd /opt/dropship/app && .venv/bin/dropship po address 503-1234567-1234567 --by 自分の名前
       ```

     - 「セラーセントラルの注文詳細で確認」と書いてあれば、セラーセントラルで確認します。**北海道・沖縄・離島なら発注しないでください**（6章の「配送対象外」）。
3. 発注したら、仕入先の注文番号を記録します。

   ```bash
   cd /opt/dropship/app && .venv/bin/dropship po mark-placed 503-1234567-1234567 --ref NETSEAの注文番号 --by 自分の名前
   ```

> 12時を過ぎた発注は、出荷が1営業日遅れます。注文の確認は午前中に終えてください。

### 5-3. 追跡番号を入力する

仕入先のサイトで追跡番号（佐川急便）が出たら入力します。

**1件ずつ入力する場合**

```bash
cd /opt/dropship/app && .venv/bin/dropship tracking add 503-1234567-1234567 佐川急便 123456789012 --by 自分の名前
```

**まとめて入力する場合**

1. 次の列の CSV を作ります（見本：`tests/fixtures/tracking_sample.csv`）。

   | 注文ID | 配送業者 | 追跡番号 | 出荷日 |
   |---|---|---|---|
   | 503-1234567-1234567 | 佐川急便 | 123456789012 | 2027/01/07 |

2. `tracking_日付.csv` という名前で `data/inbox/` に置きます。
3. 30分以内に自動で取り込まれ、Amazon に出荷通知が送られます。すぐに実行したい場合は次のコマンドです。

   ```bash
   cd /opt/dropship/app && .venv/bin/dropship run-tracking
   ```

取り込んだ CSV は `data/inbox/processed/` に移ります。

### 5-4. 週1回：販売状況を入力する

NETSEA で出品中の全商品の販売状況（販売終了・休止の表示がないか）と卸価格を確認し、CSV で入力します。

1. 次の列の CSV を作ります（見本：`tests/fixtures/supplier_status_sample.csv`）。

   | SKU | 販売状況 | 卸価格 | 在庫数 | 確認日時 |
   |---|---|---|---|---|
   | NICOTT-KB-3SET | 販売中 | 1000 | | 2027-01-06 09:00 |

   - 販売状況は `販売中` / `要確認` / `販売終了` のどれかです。
   - 在庫数は、仕入先が在庫数を出している場合だけ書きます。
2. `supplier_status_日付.csv` という名前で `data/inbox/` に置きます。1時間以内に反映されます。

> **確認が7日より古くなると、その商品は安全のため Amazon の在庫が0になり、注文も要確認になります。** 毎週必ず入力してください。仕入先の長期休業（年末年始など）の前は、休業日の設定（3-5）も忘れずに。

### 5-5. Slack に届く通知と対応

| 通知 | 対応 |
|---|---|
| 要確認の注文が◯件あります | 6章 |
| 仕入先サイトでの発注が◯件増えました | 5-2 |
| 追跡番号が未登録で出荷期限が近い注文が◯件あります | 仕入先に発送状況を確認し、5-3 で入力 |
| 発注待ちの注文がキャンセルされました | **その注文は発注しない**。発注済みなら仕入先に取消連絡 |
| 発注済みの注文がキャンセルされました | 仕入先に取消連絡。間に合わなければ受取拒否・返品の手配 |
| Amazonの在庫数を◯件変更しました | 内容を確認（販売終了で在庫0になった商品は、出品を続けるか判断） |
| 価格・利益率の確認が必要な商品があります | 値上げ → セット内容の変更 → 出品停止 の順で検討し、SKU対応表を更新 |
| SKU対応表にエラーがあります | 7章。直すまでは前回の正しい対応表で動き続けます |
| 定期処理が止まっている可能性があります | 7章 |

---

## 6. 「要確認」の注文の見方と対応手順

「要確認」は、**システムが自動で発注しなかった注文**です。人が判断するまで、何も起きません。

### 6-1. 一覧を見る

```bash
cd /opt/dropship/app && .venv/bin/dropship review list
```

表示の例：

```
■ 503-1234567-1234567  [要確認]  25,000円  地域:本州等  出荷期限:2027-01-08 23:59
    - 高額注文: 注文金額25000円が上限20000円を超えています（高額注文）
```

### 6-2. 対応方法は3つ

| やりたいこと | コマンド |
|---|---|
| 確認した結果、**発注してよい** | `dropship review approve 注文ID --by 自分の名前 --note "理由"` |
| SKU対応表などを**直したので、もう一度自動チェック**したい | `dropship review recheck 注文ID --by 自分の名前` |
| **発注しない**（キャンセルする） | `dropship review cancel 注文ID --by 自分の名前 --reason "理由"` |

- コマンドの前には `cd /opt/dropship/app && .venv/bin/` を付けてください。
- `cancel` はシステム上の記録です。**Amazon 側のキャンセル手続きはセラーセントラルで行ってください。**
- 承認した注文は、次の実行（15分以内）で発注一覧に載ります。

### 6-3. 理由ごとの対応

| 表示される理由 | 意味 | 対応 |
|---|---|---|
| **SKU対応表**：対応表にないSKU | 対応表に載っていない商品の注文 | 対応表に追加して `recheck`。出品しているつもりがない商品ならセラーセントラルで出品を確認 |
| **自動処理の範囲**：数量が◯個です／複数SKU | 2個以上、または複数商品の注文（初期は自動処理しない） | 在庫を確認できれば `approve` |
| **出品状態**：出品停止・販売終了 | 対応表で止めている商品 | 仕入先で買えるなら `approve`、買えなければ購入者に連絡して `cancel` |
| **在庫・販売状況**：一度も記録されていません／古すぎます | 販売状況の確認が7日以上前、または未入力 | NETSEA で販売中か確認 → 販売状況CSVを入力して `recheck` |
| **在庫・販売状況**：販売終了／要確認 | 仕入先で買えない可能性 | NETSEA で確認。買えれば `approve`、買えなければ購入者に連絡（運営文書「5-1 発送時期の案内」）して `cancel` |
| **利益率**：下限20%未満 | 卸価格の値上げ、価格設定の誤りなど | 赤字でも出荷するか判断（`approve` / `cancel`）。その後、販売価格を見直す |
| **出荷期限**：間に合いません | 今発注しても出荷期限を過ぎる | 仕入先に当日出荷を相談 → できれば `approve`。できなければ購入者に連絡して `cancel` |
| **高額注文** | 20,000円を超える注文 | 不審な点がなければ `approve` |
| **連続注文** | 同じ住所・購入者から72時間以内に3件以上 | 転売・不正の可能性。注文内容を見比べ、問題なければ `approve` |
| **配送地域**：配送対象外の地域 | 北海道・沖縄・離島への注文（配送設定の漏れ） | 購入者に連絡して `cancel`。**セラーセントラルの配送設定を確認** |
| **配送地域**：判定できません | 郵便番号が読めない | セラーセントラルで住所を確認し、問題なければ `approve` |
| **特殊な注文**：ギフト／日時指定 | 仕入先が対応できない可能性 | 仕入先が対応できれば `approve` |
| 発注失敗／発注結果が不明 | 発注処理でエラー | NETSEA で発注済みか確認。未発注なら `approve`（**二重発注に注意**） |
| 出荷通知に失敗／結果が不明 | Amazon への出荷通知がエラー | セラーセントラルで出荷済みになっているか確認。なっていなければ手動で出荷通知 |
| 発注後キャンセル | 発注済みの注文が Amazon でキャンセルされた | 仕入先に取消連絡。取消できたら `cancel` |

### 6-4. 注文の履歴を見る

その注文を「いつ・誰が・どう判断し・何をしたか」を確認できます。

```bash
cd /opt/dropship/app && .venv/bin/dropship audit show 503-1234567-1234567
```

---

## 7. よくあるエラーと対処法

| 表示 | 原因 | 対処 |
|---|---|---|
| `設定ファイルがありません: …business.yaml` など | 設定ファイルのコピー忘れ | 3-5 の手順でコピー |
| `設定項目が足りません` / `… が不正です` | 設定ファイルの書き間違い | 直前に編集した行を確認。字下げ（行頭の空白）がずれていないか、`:` の後に空白があるか |
| `SKU対応表にエラーがあります` | CSV の書き間違い | `dropship sku validate` で行番号を確認して直す。直すまでは前回の正しい対応表で動きます |
| `必須の列がありません` | 列名が変わった、または区切りがコンマでない | 1行目を見本と同じにする。Excel では「CSV UTF-8」で保存 |
| `PII_ENCRYPTION_KEY が設定されていません` | `.env` にキーがない | 3-4 の手順2 |
| `個人情報を復号できません（鍵が違う可能性）` | 暗号化キーが変わった | 控えておいた元のキーに戻す |
| `LWA の認証情報が .env にありません` | `.env` の書き漏れ | 3-4 |
| `HTTP 401` / `HTTP 403` | 認証情報の誤り・期限切れ、ロール不足 | セラーセントラルでアプリの承認状態を確認し、リフレッシュトークンを取り直す |
| `Amazonから注文を取得できませんでした` | Amazon の障害・通信エラー | 自動で次回やり直します。続く場合は Amazon の障害情報を確認 |
| `佐川急便の CarrierCode が未設定です` | `config/carriers.yaml` が `TODO_VERIFY` のまま | 3-5 の手順3 |
| `追跡番号の形式が佐川急便のものではありません` | 番号の打ち間違い（佐川急便は数字12桁） | 番号を確認。ハイフン・空白は自動で取り除きます |
| `発注完了が記録されていません。先に dropship po mark-placed を実行してください` | 発注の記録を忘れた | 5-2 の手順3 を実行してから、追跡番号を入力 |
| `すでに別の追跡番号で出荷済みです` | 1つの注文に2つ目の追跡番号（分割出荷） | セラーセントラルで手動対応 |
| `現在のステータス（…）では…できません` | その注文の今の状態ではできない操作 | `dropship audit show 注文ID` で状態を確認 |
| `中止: … はすでに実行中です` | 同じ処理が動いている最中 | 数分待ってからやり直す（二重実行を防ぐための正常な動作） |
| `定期処理が止まっている可能性があります` | サーバー停止、タイマー停止、エラーの連続 | `systemctl list-timers 'dropship-*'` で予定を確認。`journalctl -u 'dropship@*' --since today` でエラーを確認 |
| `販売状況の確認が古すぎます` で在庫が0になった | 販売状況CSVを7日以上入力していない | 5-4 の手順で入力（1時間以内に在庫が戻ります） |

**それでも解決しないとき**は、表示されたメッセージと、実行したコマンドを開発者に伝えてください。
エラーメッセージには、購入者の個人情報は含まれないようになっています。

---

## 8. コマンド一覧

すべて `cd /opt/dropship/app && .venv/bin/` を前に付けて実行します。
`dropship` の直後に `--dry-run` を付けるとドライラン、`--no-dry-run` を付けると本番で実行します（付けなければ設定ファイルのとおり）。例：`dropship --dry-run run-orders`

| コマンド | 内容 |
|---|---|
| `dropship run-orders` | 注文取得 → チェック → 発注一覧（通常は15分ごとに自動） |
| `dropship run-tracking` | 追跡番号CSVの取り込み → 出荷通知（通常は30分ごとに自動） |
| `dropship run-inventory` | 販売状況CSVの取り込み → Amazon の在庫数に反映（通常は1時間ごとに自動） |
| `dropship alerts` | 出荷期限アラート |
| `dropship report --date 2027-01-06` | 日次レポートを送る（日付を省くと前日） |
| `dropship maintenance` | 個人情報の削除・バックアップ |
| `dropship health` | 定期処理が止まっていないか確認 |
| `dropship review list` | 要確認の一覧 |
| `dropship review approve / recheck / cancel 注文ID --by 名前` | 要確認への対応 |
| `dropship po list` | 手動発注の一覧を作る |
| `dropship po mark-placed 注文ID --ref 仕入先注文番号 --by 名前` | 発注完了を記録 |
| `dropship po address 注文ID --by 名前` | 発注用に配送先を表示 |
| `dropship tracking add 注文ID 配送業者 追跡番号 --by 名前` | 追跡番号を入力 |
| `dropship listing generate [SKU…]` | 出品文言の下書きを作る（SKUを省くと全件） |
| `dropship listing approve / reject SKU --by 名前` | 出品文言の承認・差し戻し |
| `dropship sku validate` | SKU対応表の書式チェック |
| `dropship audit show 注文ID` | 注文の処理履歴 |

---

## 9. ファイルの置き場所

| 場所 | 中身 | 編集 |
|---|---|---|
| `config/` | 設定ファイル | 人が編集 |
| `.env` | 認証情報（秘密） | 人が編集。**誰にも見せない** |
| `data/sku_master.csv` | SKU対応表 | 人が編集 |
| `data/inbox/` | 追跡番号・販売状況CSVの投入口 | 人が置く |
| `data/inbox/processed/` | 取り込み済みのCSV | — |
| `data/outbox/manual_orders.csv` | 手動発注の一覧 | 見るだけ |
| `data/outbox/listings/` | 出品文言の下書き | 見るだけ |
| `data/db/app.sqlite3` | 注文データ（本番） | 触らない |
| `data/db/app.dryrun.sqlite3` | 注文データ（ドライラン） | 触らない |
| `data/db/backups/` | 毎日のバックアップ（7日分） | 触らない |
| `docs/` | 設計書・チェックリスト・要件 | — |

> `.env`・`config/business.yaml`・`data/` の中身は、個人情報や秘密情報を含むため GitHub には保存されません。サーバーの故障に備えて、`.env` の値と暗号化キーは別の場所にも控えておいてください。

---

## 10. 開発者向けの情報

- 設計書：[docs/design.md](docs/design.md)
- 出品文言の要件：[docs/requirements-listing.md](docs/requirements-listing.md)
- 決定事項とタスク：[docs/phase1-tasks.md](docs/phase1-tasks.md)
- 本番切り替え前チェックリスト：[docs/go-live-checklist.md](docs/go-live-checklist.md)

### テストの実行

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]" && .venv/bin/pytest
```

### 未実装・要確認の部分

| 項目 | 状態 |
|---|---|
| SP-API 注文取得（Orders API v2026-01-01 searchOrders） | 未実装。公式リファレンス確認後に `src/dropship/adapters/amazon/spapi.py` に実装する。それまでは `amazon.client: mock` |
| SP-API 出荷通知（Orders API v0 confirmShipment） | 実装済み。本番前に公式リファレンスで形式を再確認 |
| SP-API 在庫更新（Listings Items API patchListingsItem） | 実装済み。本番前に `productType` の指定方法を再確認 |
| 日本の配送業者コード | セラーセントラルのヘルプで確認して `config/carriers.yaml` に設定 |
| EmailAdapter / ApiAdapter | インターフェースのみ。対応する仕入先が決まったら実装 |
| 自社名義の納品書PDF | 未実装（Drop-カネイシは納品書なしで出荷するため初期は不要） |
