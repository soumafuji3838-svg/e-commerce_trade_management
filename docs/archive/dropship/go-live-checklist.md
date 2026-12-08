# 本番切り替え前チェックリスト

`config/settings.yaml` の `dry_run: false`（本番）にする前に、上から順に確認してください。
1つでも「いいえ」がある間は、ドライランのまま運用します。

記入欄：確認日と確認者を書き込んでください。

---

## A. Amazon・アカウント

- [ ] 大口出品アカウントで、出品者出荷（FBM）の出品ができている
- [ ] SP-API の開発者登録が承認されている
- [ ] 制限付きロール「Direct-to-Consumer Delivery」の承認状況を確認した
  - 承認済み → 住所を自動で取得する
  - 未承認 → 「住所なしモード」で運用する（発注時にセラーセントラルで住所を確認）
- [ ] 非公開アプリを自己認可し、リフレッシュトークンを取得した
- [ ] セラーセントラルの配送設定で **北海道・沖縄・離島を配送対象外** にした
- [ ] Amazon の出荷作業日数（リードタイム）を **2営業日** に設定した
- [ ] セラーセントラルの休業日（年末年始など）を仕入先の休業に合わせた
- [ ] 特定商取引法の表記を、開業日（2027-01-01）以降に掲載した（運営文書 1章）

## B. 設定ファイル・認証情報

- [ ] `.env` を作り、次を入れた（値はチャットや git に出していない）
  - [ ] `LWA_CLIENT_ID` / `LWA_CLIENT_SECRET` / `LWA_REFRESH_TOKEN`
  - [ ] `SPAPI_SELLER_ID`（出品者ID）
  - [ ] `SLACK_WEBHOOK_URL`
  - [ ] `PII_ENCRYPTION_KEY`（作成し、別の安全な場所にも控えた）
- [ ] `.env` の権限を所有者のみ（`chmod 600 .env`）にした
- [ ] `config/business.yaml` に屋号・送り主名（SFデリバリー）を入れた
- [ ] `config/suppliers.yaml` に仕入先の締め時刻・発送日数・**休業日**を入れた
- [ ] `config/carriers.yaml` の `amazon_code` を、セラーセントラルのヘルプ「フィードで複数の出荷を確認する」の一覧の値にした（`TODO_VERIFY` が残っていると出荷通知を送りません）
- [ ] `config/shipping_fees.yaml` の `remote_island_postal_prefixes` に仕入先の離島リストを入れた
- [ ] `config/settings.yaml` の `amazon.client` を `spapi` にした（注文取得の本実装が終わってから）
- [ ] `config/settings.yaml` の `notify.channel` を `slack` にし、テスト通知が届いた

## C. SKU対応表・商品

- [ ] `data/sku_master.csv` を作り、`dropship sku validate` が OK になった
- [ ] 全SKUの卸価格（取引申請の承認後の実価格）を入れた
- [ ] 全SKUの販売価格が、必要販売価格（`dropship listing generate` で表示）以上になっている
- [ ] 全SKUの `supplier_item_code`（セットの内訳を含む）を仕入先サイトと照合した
- [ ] 販売状況CSVを取り込み、`dropship run-inventory` で在庫数が意図どおりになった
- [ ] 出品文言を生成・承認し、セラーセントラルに貼り付けた

## D. 仕入先

- [ ] 送り主が「SFデリバリー」になることを仕入先の仕様で確認した
- [ ] 納品書・請求書・販促物が同梱されないことを確認した
- [ ] **自分宛てにテスト注文を1件出し**、届いた荷物で送り主と同梱物を確認した
- [ ] 欠品・遅延時の連絡方法と、追跡番号の確認方法を把握した

## E. 動作確認（ドライランで実施）

- [ ] `dropship run-orders` で、実際の注文（またはサンドボックス）が取得・判定された
- [ ] 要確認の注文が `dropship review list` に理由つきで表示された
- [ ] 発注一覧（`data/outbox/DRYRUN_manual_orders.csv`）に送り主・同梱物の指示が入っていた
- [ ] `dropship po mark-placed` → `dropship tracking add` → `dropship run-tracking` の流れを試した（ドライランでは Amazon に送らない）
- [ ] `dropship report` の日次レポートが Slack に届いた
- [ ] `dropship health` が「問題なし」になった
- [ ] ログ・通知・CSV に購入者の氏名・住所が出ていないことを目で確認した

## F. サーバー（VPS）

- [ ] サーバーのタイムゾーンを日本時間にした（`timedatectl set-timezone Asia/Tokyo`）
- [ ] 専用ユーザー `dropship` で動かし、`/opt/dropship` の権限を絞った
- [ ] `deploy/systemd/` のタイマーを有効にし、`systemctl list-timers` で次回実行時刻が出ている
- [ ] バックアップ（`data/db/backups/`）が毎日作られている
- [ ] サーバーへのログインは鍵認証のみにした

## G. 切り替え

- [ ] `config/settings.yaml` を `dry_run: false` にした
- [ ] 切り替え後、最初の1週間は毎日 `dropship review list` と Slack を確認する
- [ ] 最初の数件は、発注前に発注一覧の内容を目で確認する

---

確認日：　　　　　　　確認者：
