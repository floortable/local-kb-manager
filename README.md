# Local KB Manager

手元にあるKB記事のJSONをSQLiteに取り込み、検索・閲覧できるローカルKB管理ツールです。記事の版、変更差分、製品、添付メタデータを管理します。入力はローカルディレクトリから読み取ります。

## Composeで起動

Docker EngineとComposeが必要です。Ubuntuのローカルディスク上に、実行UID/GIDで書き込めるDBディレクトリを作ります。

```sh
mkdir -p data/database data/incoming
VKI_UID="$(id -u)" VKI_GID="$(id -g)" docker compose up -d --build
docker compose logs migrate kb-importer
curl http://127.0.0.1:8080/readyz
```

ブラウザで [Local KB Manager](http://127.0.0.1:8080/) を開くと、ダッシュボード、KB検索、記事詳細と保存済みの版・変更履歴を利用できます。集計は取り込み済みのローカルDBに基づきます。ダッシュボードと詳細のJSONは `GET /api/v1/overview` と `GET /api/v1/articles/{articleNumber}`（任意の `version` 指定）でも確認できます。

スタンドアロン版Composeを利用する場合は、上記の `docker compose` を `docker-compose` に置き換えます。

入力ディレクトリは `VKI_INCOMING_DIR`（既定 `./data/incoming`）、DBディレクトリは `VKI_DATABASE_DIR` で指定します。ホスト側の入力直下にある `*.json` を起動時と定期走査で検出します。走査間隔は `VKI_SCAN_SECONDS`（既定300秒）です。上書きの中間版をすべて残すには、版ごとに別のファイルを配置してください。

`VKI_DISPLAY_TZ` は更新日時・添付表示日時の解釈用のIANAタイムゾーンです。既定では原値を保持し、そのUTC値は空欄になります。設定は初回取り込み前に決定してください。後から設定を変えても取り込み済みデータは自動変換されません。

入力は1ファイルにつき1記事です。次の例を `data/incoming/example.json` に保存すると取り込めます。

```json
{
  "articleNumber": "123",
  "title": "Example service restart",
  "url": "https://example.org/kb/123",
  "products": ["Example Platform"],
  "body": "Issue\nThe service is unavailable.\n\nResolution\nCheck the service status.",
  "Status": "ok",
  "parsed": true,
  "fetchedAt": "2026-01-02T03:04:00Z"
}
```

## ローカル確認

```sh
mkdir -p data/database data/incoming
PYTHONPATH=backend python3 -m vki migrate
PYTHONPATH=backend python3 -m vki scan --incoming data/incoming
PYTHONPATH=backend python3 -m unittest discover -s tests -v
```

成功取得の原JSONは `fetch_events` に、版は `article_versions` に、現行版の切替と差分は `article_changes` に保存します。遅延した取得でも本文の版と取得イベントを保持します。取得日時が不明な成功データは、既存の現行版を置き換えません。失敗取得は最小限の監査情報を保持します。添付メタデータは `article_attachments` を参照してください。

## 検索API

```sh
curl -G http://127.0.0.1:8080/api/v1/search --data-urlencode 'q=KB 123'
curl -G http://127.0.0.1:8080/api/v1/search --data-urlencode 'q=/var/log' --data-urlencode 'mode=substring'
```

`mode` は `auto`、`kb_id`、`fulltext`、`substring`。絞り込みは `product`、`filename`、`attachment_state` と、`fetched_from` / `fetched_to`、`updated_from` / `updated_to` を受け付けます。日時にはUTCオフセットを指定します。開始は含み、終了は含みません。ページは `page` と `limit` で指定します。

マイグレーション002は保存済みの現行版から全文・部分一致索引を作成します。コンテナのSQLiteにはFTS5の `unicode61` と `trigram` が必要です。
