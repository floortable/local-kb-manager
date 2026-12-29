# Local KB Manager

手元にあるKB記事のJSONをSQLiteに取り込み、検索・閲覧できるローカルKB管理ツールです。記事の版、変更差分、製品、添付メタデータを管理します。入力はローカルディレクトリから読み取ります。

## Composeで起動

このREADMEでいう「標準のCompose構成」は、リポジトリ直下の `compose.yaml` だけを使う構成です。DB更新用の `migrate`、JSON取り込み用の `kb-importer`、画面とAPIを提供する `kb-web` が含まれます。下の起動例では `-f` を省略しています。意味検索には `compose.semantic.yaml`、取り込み済みJSONの自動アーカイブには `compose.archive.yaml` を、使用する機能に応じて追加します。

Docker EngineとComposeが必要です。Ubuntuのローカルディスク上に、実行UID/GIDで書き込めるDBディレクトリを作ります。

```sh
mkdir -p data/database data/incoming
VKI_UID="$(id -u)" VKI_GID="$(id -g)" docker compose up -d --build
docker compose logs migrate kb-importer
curl http://127.0.0.1:8080/readyz
```

ブラウザで [Local KB Manager](http://127.0.0.1:8080/) を開くと、トップページでKBの検索と集計を確認できます。検索結果から記事詳細と保存済みの版・変更履歴を開けます。集計と詳細のJSONは `GET /api/v1/overview` と `GET /api/v1/articles/{articleNumber}`（任意の `version` 指定）でも確認できます。

「KBの最終更新日」では、現行版の参照元更新日で各KBを1件ずつ集計します。30日（日別）、13週（週別）、12か月（月別）、全期間（年別）、直近365日のカレンダーを切り替えられます。棒やカレンダーの日付から該当期間の検索結果を開けます。更新日が不明なKBは集計対象外です。

詳細検索の更新日シークバーは直近1年を拡大表示します。表示範囲を切り替えても検索条件は維持されます。

意味検索を有効にした環境では、索引済みの現行KBを内容の類似性でグループ化し、「更新が増えたテーマ」に表示します。UTCの当日を除く直近28日とその前の28日で、件数と索引済みKB中の構成比を比較します。見出しには代表KBのタイトルを使います。索引済み件数が不足している期間は傾向の表示を見送ります。

ダッシュボードの「製品別の推移とテーマの地図を開く」から傾向分析画面を開けます。製品別の13週の更新推移と、保存済みの履歴で更新日の間隔が3年以上あるKBを確認できます。意味検索の索引が揃っている場合は、製品とテーマの前4週・直近4週の比較と、各テーマから最大40件を抽出した2次元の地図も表示します。いずれも取得日ではなく参照元の更新日を使います。

記事詳細の「AI分析」では、対象版のプロンプトと回答Schemaを取得し、AIの回答JSONを取り込めます。項目ごとのレビュー・修正と分類候補の管理にも対応します。設定とAPIは [KBのAI分析とレビュー](docs/AI_ANALYSIS_API.md) を参照してください。

スタンドアロン版Composeを利用する場合は、上記の `docker compose` を `docker-compose` に置き換えます。

### .envでCompose構成を選ぶ

リポジトリ直下の `.env` に、使う構成に対応する `COMPOSE_FILE` を **1行だけ** 書きます。すでに設定があれば、その行を編集してください。UbuntuとmacOSではファイル名を `:` で区切り、`compose.yaml` を先頭に置きます。

| 構成 | `.env` の1行 |
| --- | --- |
| 標準 | `COMPOSE_FILE=compose.yaml` |
| 意味検索 | `COMPOSE_FILE=compose.yaml:compose.semantic.yaml` |
| 自動アーカイブ | `COMPOSE_FILE=compose.yaml:compose.archive.yaml` |
| 意味検索と自動アーカイブ | `COMPOSE_FILE=compose.yaml:compose.semantic.yaml:compose.archive.yaml` |

リポジトリ直下で以下を実行すると、`.env` の構成でサービスを確認し、起動できます。

```sh
docker compose config --services
docker compose up -d --build
```

意味検索を選ぶと、サービス一覧に `kb-indexer` が加わります。自動アーカイブのディレクトリと権限は [自動アーカイブの手順](#ubuntuで取り込み済みjsonをアーカイブ) を参照してください。`.env` で選ぶ場合は `-f` を省略します。コマンドに `-f` を付けた場合は、そのファイル指定が優先されます。[Docker ComposeのCOMPOSE_FILE仕様](https://docs.docker.com/compose/how-tos/environment-variables/envvars/#compose_file)

### コマンド末尾のサービス名

`docker compose up -d --build` は、選んだ構成の全サービスを起動・更新します。`docker compose up -d --build kb-web` の末尾にある `kb-web` は、画面とAPIのサービスを更新対象にする指定です。Composeは必要な依存サービス（この場合は `migrate`）も処理します。対象に指定していない `kb-importer` や `kb-indexer` の更新には、サービス名を省略するか、それらも指定してください。

`docker compose logs migrate kb-web` では、末尾の名前はログの表示対象です。`docker compose exec -T kb-web ...` では、コマンドを実行するコンテナを指定します。

## 既存環境のDBマイグレーション

既存環境では、更新後に **`docker compose up -d --build`** を実行すると、Composeの `migrate` サービスがSQLiteの未適用マイグレーションを順に実行します。Web、Importer、意味検索のIndexerは、マイグレーションが正常に完了してから起動します。再取得機能にはスキーマ **13以上** が必要です。

### 更新と事前バックアップ

1. リポジトリのディレクトリで作業します。現在の `.env` とDBの保存先を使い、`VKI_DATABASE_DIR`、`VKI_UID`、`VKI_GID` の指定を維持してください。
2. `docker compose stop` でサービスを停止します。別プロセスからDBに書き込んでいる場合は、それも止めます。DBディレクトリ全体を別の場所へバックアップします。既定は `./data/database` です。設定を変えている場合は、`VKI_DATABASE_DIR` が指すディレクトリをバックアップしてください。SQLiteの補助ファイルやキューも含めて保存します。
3. 更新後のコードで起動し、ログと応答を確認します。

```sh
git pull --ff-only
docker compose up -d --build
docker compose ps -a
docker compose logs migrate
curl -fsS http://127.0.0.1:8080/readyz
```

停止・起動・確認には、普段と同じCompose構成を使ってください。`.env` の `COMPOSE_FILE` で設定済みなら、上記のコマンドをそのまま使えます。普段 `-f` で指定している場合は、各コマンドに同じファイルを指定してください。ポートを変更している場合は `/readyz` のURLも合わせます。

`docker compose ps -a` で `migrate` が `Exited (0)`、`/readyz` がHTTP 200なら更新完了です。スキーマ番号は、起動したWebコンテナで次のように確認できます。

```sh
docker compose exec -T kb-web python -c 'from vki.__main__ import connect, schema_version; db = connect(read_only=True); print(schema_version(db)); db.close()'
```

起動前にマイグレーションだけを実行する場合は、サービスを停止した状態で `docker compose run --rm --build migrate` を実行します。成功後に通常の `up -d --build` に進みます。同じスキーマへの再実行は適用済みの変更を飛ばします。失敗時は `docker compose logs migrate` でエラーを確認し、DBディレクトリを削除せずに原因を解消してから再実行してください。

## プロキシが必要なUbuntu

最初に `docker pull python:3.13-slim` を試し、ベースイメージを取得できるか確認します。UbuntuのシェルやComposeの `.env` にプロキシを設定していても、Dockerデーモンは別プロセスです。通常のrootful Docker Engineでは、管理者が既存の `/etc/docker/daemon.json` に次の設定をマージします。接続先は環境に合う値に置き換えてください。

```json
{
  "proxies": {
    "http-proxy": "http://proxy.example.org:3128",
    "https-proxy": "http://proxy.example.org:3128",
    "no-proxy": "localhost,127.0.0.1,::1"
  }
}
```

内部レジストリへ直接接続する場合は、そのホストを `no-proxy` に追加します。設定を適用するためのDocker再起動は、同居するコンテナへの影響を確認してから実施してください。Rootless Dockerやsystemd環境変数を使用する場合は [Dockerデーモンのプロキシ設定](https://docs.docker.com/engine/daemon/proxy/) を参照してください。

```sh
sudo systemctl restart docker
docker pull python:3.13-slim
docker compose up -d --build
curl --noproxy '*' http://127.0.0.1:8080/readyz
```

組織のレジストリに互換ベースイメージがある場合は、`.env` で取得先を指定できます。Python 3.13とFTS5（`unicode61`・`trigram`）が利用でき、UbuntuホストのCPUアーキテクチャに対応するイメージを使ってください。

```dotenv
VKI_BASE_IMAGE=registry.example.org/library/python:3.13-slim
```

この場合は指定したベースイメージを `docker pull` で確認します。社内TLS検査や内部レジストリで証明書エラーが出る場合は、管理者から配布されたCAをDockerホストの信頼ストアに追加してください。[DockerのCA設定](https://docs.docker.com/engine/network/ca-certs/)

`docker pull` が成功して `docker compose build` だけが失敗する場合は、`docker buildx ls` で使用中のビルダーを確認します。別コンテナや別ホストで動くビルダーには、そちらのプロキシ・CA設定も必要です。通常構成はビルド時のパッケージダウンロードを行いません。[意味検索の試作](#ローカル意味検索の試作)を有効にした場合は、ビルド時に推論ライブラリと公開モデルをダウンロードします。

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
  "status": "ok",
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

## 注目KB

ヘッダーの「注目KB」は、取り込んだ新着・更新をKB単位で表示します。初期表示は直近30日に取り込んだ「重要度 高」で、参照元のKB更新日時が新しい順です。更新日時を比較できない場合は取り込み日時で並べます。期間は7・30・90日から選べます。「すべて」「未判定を含むKB」も選択できます。

セキュリティ、業務停止、サポート期限、対象製品、対処の削除などを、記事の追加・削除行やメタデータの差分からルールで抽出します。新着は本文全体を候補にします。出力は変更の抜粋、記事に記載された対象製品、判定理由です。ルール判定に外部AIや分析登録トークンは不要です。個別記事のAI分析で変更を「高」と評価した場合は、その変更も一覧に加わります。本文が揃わない取得や読めない差分は未判定として表示します。取り込み側でまだ検出していない変更は件数に含まれません。ルールに当てはまらない重要記事もあり得るため、未判定が0件でも見逃しがないことを保証するものではありません。

更新後は [既存環境のDBマイグレーション](#既存環境のdbマイグレーション) に沿って、スキーマ16を適用してください。保存済みのAI概要と検索補助語は更新時に検索索引へ反映されます。

## 検索API

トップページでは、入力を約150ミリ秒止めると検索結果が更新されます。検索方式、製品、添付条件、1ページの表示件数は「詳細条件」を開いて設定できます。検索結果には総件数と総ページ数を表示し、既定は1ページ50件です。

検索語をダブルクォートで囲むと、KBの現行版のタイトルまたは本文にその文字列が連続して現れることが必須になります。英字の大文字・小文字は区別せず、空白や記号は入力どおりに照合します。複数の引用句はすべて必須です。`"network timeout" 接続障害` のように通常の検索語と併用でき、キーワード＋意味検索では、引用句で絞った候補を通常の検索語との関連度で並べます。

各検索結果にはKB番号、タイトル、概要の抜粋を表示します。本文が一致した場合は、一致語を強調した前後の文章も表示します。添付情報と更新・取得日時は記事詳細で確認できます。

通常の検索結果とトップページの「更新が新しいKB」は、参照元のKB更新日時が新しい順です。更新日時が不明な記事は末尾に表示します。KB番号の前方一致検索では完全一致した番号を先頭に出します。意味検索では、キーワードと意味の両方の関連度で並べます。

詳細条件では製品名の一部で候補を絞り、チェックボックスで複数の製品を選べます。選択した製品のいずれかに該当するKBが表示されます。KB更新日は開始日・終了日のどちらか一方でも指定でき、指定した日を含めて検索します。日付は記事に記録された更新日が基準です。更新日が不明なKBは期間指定時の対象外になります。

更新日の範囲は2つのつまみでも指定できます。上の棒グラフは全期間を最大12区間に分け、各区間に更新日があるKBの件数を示します。棒を選ぶか「期間別の件数一覧」を開くと、区間の日付と件数を確認できます。「選択期間の登録KB」は期間だけで数えた件数です。製品やキーワードも組み合わせた件数は検索結果に表示されます。

```sh
curl -G http://127.0.0.1:8080/api/v1/search --data-urlencode 'q=KB 123'
curl -G http://127.0.0.1:8080/api/v1/search --data-urlencode 'q=/var/log' --data-urlencode 'mode=substring'
```

`mode` は `auto`、`kb_id`、`fulltext`、`substring`、`hybrid`。絞り込みは `product`、`filename`、`attachment_state` と、`fetched_from` / `fetched_to`、`updated_from` / `updated_to` を受け付けます。日時にはUTCオフセットを指定します。開始は含み、終了は含みません。ページは `page` と `limit` で指定します。

`prefix=1` を指定すると、全文検索では最後の入力中の語を前方一致にし、KB番号検索では完全一致を先頭に番号の前方一致も返します。

自動検索でキーワードが0件の場合は、英数字の語1つについて、1文字の抜け・余分な文字・置換・隣り合う文字の入れ替えを補って再検索します。語の長さが4〜24文字の場合が対象です（例 `netwrok` → `network`）。この結果には画面に「表記が近い語で検索」、APIに `approximate: true` が表示されます。KB番号・全文・部分一致を明示して選んだ場合は、この再検索を行いません。

応答には、条件に一致した総件数 `total_items`、総ページ数 `total_pages`、現在の `page` と `limit` が含まれます。

複数の製品を指定するには、正式な製品名で `product` を繰り返します（例 `product=Example+Platform&product=Example+Storage`）。期間を日付で指定する場合は `updated_date_from=2026-01-01&updated_date_to=2026-01-31` のように `YYYY-MM-DD` を使います。両端の日付を含みます。

マイグレーション002は保存済みの現行版から全文・部分一致索引を作成します。コンテナのSQLiteにはFTS5の `unicode61` と `trigram` が必要です。


ブラウザーは入力・条件の変更ごとに検索の世代を進めます。APIクライアントでも、ランダムな32桁の小文字16進数を `search_client`、単調増加する整数を `search_sequence` として送れます。同じ入力の語句・統合リクエストには同じ組を使います。検索を開始せず古い処理だけを止めるには、次の組をクエリパラメーターに付けて `POST /api/v1/search/cancel` を呼びます。失効済みの検索は `409` を返します。これらのパラメーターを省略した検索も引き続き利用できます。

サーバーは成功したページ応答と意味検索候補を最長60秒再利用します。意味候補はページや表示件数が変わっても再利用し、KB取り込みや索引更新のコミット後は読み直します。意味検索が混雑、または時間切れの場合は `semantic_status` に `busy` または `timeout` を付けて語句結果を返します。

## ローカル意味検索の試作

Ubuntuで `compose.semantic.yaml` を追加して起動します。自動アーカイブも使っている場合は、以下の各コマンドに `-f compose.archive.yaml` も加えてください。

```sh
docker compose -f compose.yaml -f compose.semantic.yaml up -d --build
docker compose -f compose.yaml -f compose.semantic.yaml logs migrate kb-indexer
```

初回ビルドではPyPIとHugging Faceへのプロキシ経由のアクセスが必要な場合があります。ビルドで取得するモデルとトークナイザーは約460 MiBです。索引の作成と検索時の推論はCPUで行います。Indexerはネットワークなしで実行され、Webもイメージ内のモデルファイルで検索語を処理します。KB本文と検索語は外部の推論サービスに送信されません。

最初は登録済みKBの現行版を索引化し、その後は新規・変更版を約15秒間隔の走査で処理します。索引は既存のSQLiteに永続化されます。検索画面では「キーワード＋意味検索」が既定です。先にキーワード結果が表示され、意味検索中は回転アイコンと件数が表示されます。意味検索が完了すると、同じ条件で統合した結果とページ数に更新します。「詳細条件」でキーワード検索のみも選べます。APIで統合結果を取得する場合は、`mode=hybrid` を指定します。

```sh
curl -G http://127.0.0.1:8080/api/v1/search \
  --data-urlencode 'mode=hybrid' \
  --data-urlencode 'q=移行した後にネットワークにつながらない' \
  --data-urlencode 'product=Example Platform' \
  --data-urlencode 'updated_date_from=2026-01-01'
```

キーワード候補と、指定条件を満たす意味検索上位100件までを記事単位で統合します。意味で近かった本文は `semantic_excerpt` に入ります。索引やモデルを利用できない間は `semantic_status: "unavailable"` を返して通常の検索を続けます。KB番号を指定した場合は番号検索になります。試作はSQLite上の候補を全件比較する方式です。

索引には記事版、ソース種別、ソース版、モデルと埋め込み処理の版を記録します。現在の対象は原文です。将来はレビュー済みの症状や原因などを別のソース種別として追加でき、同じ記事版にひもづけて検索候補を統合できます。

### ビルド時に CA バンドルを指定する

PyPI や Hugging Face への接続で証明書検証エラーが発生し、接続先を検証するための CA が Ubuntu のシステム証明書ストアに登録済みの場合は、ホストの CA バンドルをビルドに渡せます。`VKI_BUILD_CA_BUNDLE` に読み取り可能な PEM 形式の CA バンドルの絶対パスを指定し、`compose.semantic-ca.yaml` を追加してください。独自のバンドルを使う場合は、ダウンロード先とリダイレクト先の検証に必要な CA をすべて含めてください。

```sh
export VKI_BUILD_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt

docker compose -f compose.yaml -f compose.semantic.yaml -f compose.semantic-ca.yaml \
  build --build-arg HTTPS_PROXY --build-arg HTTP_PROXY \
&& docker compose -f compose.yaml -f compose.semantic.yaml -f compose.semantic-ca.yaml \
  up -d
```

プロキシが必要な場合は、実行前に `HTTPS_PROXY` と `HTTP_PROXY` をエクスポートしてください。プロキシが不要な場合は、2つの `--build-arg` を省略できます。CA バンドルは BuildKit がダウンロード時に一時的にマウントし、完成イメージには含まれません。標準の CA でビルドできる場合は、通常の起動手順を使えます。

証明書エラーが続く場合や CA バンドルを更新した直後は、上の `build` に `--no-cache` を追加し、`docker compose` の直後に `--progress plain` を付けて再実行してください。CA バンドルを読み込むと、モデルの取得前に `Using the supplied build CA bundle (SSL_CERT_FILE).` と表示されます。ファイルが空またはマウントされていない場合は、その時点でビルドが停止します。

ログで CA バンドルの使用を確認できても TLS エラーが出る場合は、同じプロキシ設定と CA バンドルで、Ubuntu ホストから実際の取得先を確認してください。次のコマンドはリダイレクトをたどり、レスポンスのヘッダーだけを取得します。

```sh
model_url='https://huggingface.co/intfloat/multilingual-e5-small/resolve/614241f622f53c4eeff9890bdc4f31cfecc418b3'
for file in tokenizer.json onnx/model.onnx; do
  curl --head --location --silent --show-error --output /dev/null \
    --cacert "$VKI_BUILD_CA_BUNDLE" "$model_url/$file"
done
```

ここでも証明書検証に失敗する場合は、対象の通信に必要な CA がバンドルに含まれているか確認してください。

## Ubuntuで取り込み済みJSONをアーカイブ

既定の入力マウントは読み取り専用です。追加のComposeファイル `compose.archive.yaml` を読み込むと、Importerに `--archive` が渡り、入力マウントが書き込み可能になります。このファイルはリポジトリに含まれています。`Archive` は入力ディレクトリ配下の同じファイルシステム上に作ります。

```sh
mkdir -p /srv/kb/incoming/Archive /srv/kb/database
```

`.env` の例です。入力とArchiveの両ディレクトリに対して、指定UID/GIDがファイルの移動と作成をできるようにします。

```dotenv
VKI_INCOMING_DIR=/srv/kb/incoming
VKI_DATABASE_DIR=/srv/kb/database
VKI_UID=1000
VKI_GID=1000
```

```sh
docker compose -f compose.yaml -f compose.archive.yaml config --quiet
docker compose -f compose.yaml -f compose.archive.yaml up -d --build
docker compose logs kb-importer
```

この構成ではDBへのコミット後、SHA-256で内容を再照合してから `Archive/<UUID>/<ファイル名>` へ移します。既に保存済みで内容が一致するJSONも対象です。失敗や不正な入力は入力側に残します。移動中に出力元が同名ファイルを更新した場合も、新しいファイルを上書きせず保持します。中断時や元の名前に戻せなかった場合は入力側に `vki-pending-*.json` が残り、次の走査で再確認されます。

同じ入力ディレクトリにはImporterを1つだけ実行してください。出力元は一時ファイルへ書いてからリネームして公開してください。既存JSONを直接開いて書き換える出力元では、同時更新を安全に扱えないため自動移動を有効にしないでください。Archive内のファイルは手動で削除できます。無効に戻すには `docker compose -f compose.yaml up -d` を実行します。

## トラブルシューティング

| 症状 | 最初に確認すること |
| --- | --- |
| Composeのビルドでタイムアウトや証明書エラー | `docker pull python:3.13-slim` を試します。社内レジストリを指定済みなら、そのイメージで試してください。[プロキシ設定](#プロキシが必要なubuntu) |
| Ubuntu自身では8080に接続できるが、別PCでは表示できない | WebはUbuntuの `127.0.0.1` に公開しています。[SSHトンネルで接続](#別pcからブラウザで接続する) |
| JSONを置いたが表示されない、または失敗件数が増えた | マウント先、ファイルの位置・権限、走査間隔、[DBに記録された失敗理由](#json取り込みの失敗理由を確認する)を確認します。 |
| JSONがArchiveに移動しない | [アーカイブ用Compose設定](#ubuntuで取り込み済みjsonをアーカイブ)の有効化、DBに保存された取得結果、入力とArchiveの書き込み・リネーム権限を確認します。 |

### 別PCからブラウザで接続する

手元のPCで次を実行し、SSH接続を開いたまま [http://127.0.0.1:18080/](http://127.0.0.1:18080/) を開きます。

```sh
ssh -N -L 18080:127.0.0.1:8080 <ユーザー名>@<Ubuntuホスト>
```

Ubuntu側で `VKI_PORT` を変えた場合は、コマンド末尾の `8080` をその値に置き換えます。複数人で共有する場合は、認証付きリバースプロキシ経由で接続してください。

### LANからSSHなしで接続する

Ubuntu側の `.env` に、UbuntuのLAN側IPアドレスを指定します。次は例です。

```dotenv
VKI_BIND_IP=192.168.1.20
```

自動アーカイブを使っている場合は、両方のComposeファイルを指定してWebサービスの設定を反映します。

```sh
sudo docker compose -f compose.yaml -f compose.archive.yaml up -d kb-web
```

別PCから `http://192.168.1.20:8080/` に接続します。Webサービスには利用者認証がなく、接続できる端末はKB本文を閲覧できます。公開インターネットや信頼範囲外から使う場合は、localhost待ち受けのまま、認証とHTTPSを備えたリバースプロキシかVPN経由で接続してください。

### JSON取り込みの失敗理由を確認する

入力ディレクトリ直下にある `*.json` が対象です。Composeを起動したディレクトリで `docker compose ps -a` と `docker compose logs --tail=100 migrate kb-importer` を実行し、起動状態と走査時のエラーを確認します。アーカイブ用の構成で起動している場合は、必要に応じて同じ `-f` 指定を使ってください。

ダッシュボードの「要対応の入力ファイル」は、直近の走査で失敗し、入力側に残っているファイルの件数です。修正後に取り込めたファイルや、入力側から移したファイルは、次の走査で件数から外れます。次のコマンドでは、記事本文・URL・ファイル名を表示せず、過去の取得失敗と要対応のファイルエラーを確認できます。

ダッシュボードの要対応一覧には、JSONから読み取れたKB番号、エラーの理由、入力ファイル名が表示されます。JSON自体を読めないなど、番号を確認できない場合は「KB番号不明」と表示します。製品別の登録KBは上位6製品が先に表示され、「全製品を表示」から製品名で絞り込めます。

```sh
docker compose exec -T kb-web python - <<'PY'
import os
import sqlite3
from pathlib import Path

uri = Path(os.environ["VKI_DB"]).as_uri() + "?mode=ro"
with sqlite3.connect(uri, uri=True) as db:
    print("取込記録時刻 | Status | parsed | 取得エラー")
    for row in db.execute("""
        SELECT ingested_at, status, parsed, error
        FROM fetch_events
        WHERE error IS NOT NULL
        ORDER BY id DESC LIMIT 10
    """):
        print(*row, sep=" | ")
    print("最終確認時刻 | ファイルエラー | 件数")
    for row in db.execute("""
        SELECT max(checked_at), error, count(*)
        FROM import_files
        WHERE error IS NOT NULL
        GROUP BY error
        ORDER BY max(checked_at) DESC
    """):
        print(*row, sep=" | ")
PY
```

| エラー | 確認する項目 |
| --- | --- |
| `unsuccessful_scrape` | `status`（互換表記 `Status`）が文字列の `"ok"` で、`parsed` がJSONの真偽値 `true` か確認します。状態キーが両方ある場合は同じ値が必要です。 |
| `invalid_article` | `articleNumber` が数字のみの文字列で、`title`・`body`・`url` が空でない文字列か確認します。 |
| `invalid_products` | `products` が文字列の配列か確認します。製品情報が空なら `[]` を使います。 |
| `suspected_fallback` | 本文にログイン画面やアクセス拒否の応答が混じっていないか確認します。 |
| `invalid_json` | UTF-8で、1ファイルに1つのJSONオブジェクトが入っているか確認します。 |
| `unreadable_file` | 実行UID/GIDの読み取り権限、ファイルサイズ上限の8 MiB、走査中にファイルが更新されていないかを確認します。 |

修正済みのJSONは次回走査で取り込まれます。失敗履歴は監査用に残ります。失敗したファイルは自動アーカイブの対象外です。

小文字の `status` を未対応の旧版で取り込んだ場合は、更新後に通常のCompose構成（アーカイブ使用時は同じ `-f` 指定）で `docker compose up -d --build` を実行してください。マイグレーション003により、入力フォルダに残っている `unsuccessful_scrape` のファイルを再判定します。再判定が成功すると要対応の件数から外れ、過去の失敗は取得履歴に残ります。

## Chrome拡張機能

Local KB Queueは、閲覧中の対象URLから記事番号を抽出し、Local KBのAPIに照会します。拡張機能2.0では、未取得・更新ありの記事を番号だけキューに登録する方式と、記事の本文を直接登録する方式を選べます。対象URL、接続先、ニックネームなどはChromeのプロファイルごとに保存します。

### Windowsでインストールする（共有キュー）

Windowsでは、Ubuntu側のLocal KBが共有ファイルに追記する方式を使います。**Windows PCへのPythonのインストール、ヘルパー登録、拡張機能IDの入力は不要です。** 先にUbuntu側で [共有キュー](#複数人で未取り込み番号を集める) を有効にしてください。

1. Windows PCでLocal KBのダッシュボードを開き、**拡張機能をダウンロード（ZIP）**を押します。ZIPを固定のフォルダに展開します。同じ画面でインストール方法とアイコンの意味も確認できます。
2. Chromeで `chrome://extensions/` を開き、**デベロッパー モード**をオンにします。
3. **パッケージ化されていない拡張機能を読み込む**を押し、展開先の `chrome-extension` フォルダ（`manifest.json` があるフォルダ）を選びます。
4. Chromeの拡張機能メニューから **Local KB Queue** をピン留めし、フクロウアイコン → **設定**を開きます。
5. 次の項目を設定し、**閲覧中のKBを自動確認する**と**未取得または更新ありの場合に自動で連携する**をオンにして保存します。Chromeが表示する対象サイトとLocal KBへのアクセスを許可します。

| 項目 | 設定値 |
| --- | --- |
| 対象KBサイト | ドメイン名（例 `kb.example.org`）。特定パスに限定する場合は番号部分を `{id}` に置き換えたURL。複数ある場合は1行ずつ。 |
| Local KBのURL | Windows側のChromeで開けるLocal KBのURL。例 `https://kb.example.org` |
| 共有キューのトークン | Ubuntu側の `.env` に設定した `VKI_SHARED_QUEUE_TOKEN` の値 |
| 連携する内容 | `タイトルと本文も直接登録`（新規設定の既定）または `KB番号のみ` |
| このChromeのニックネーム | 任意。以降のサーバーへの通知・直接登録に添付されます。 |
| ページの更新日時を示すCSSセレクター | 更新版も再取得する場合に指定。[設定方法](#更新されたkbを再取得する) |
| ローカル追記先 | 空欄 |

ドメイン名だけを指定すると、そのホストのHTTP/HTTPSページで `articleId=123`、`articleNumber=123`、`/kb/123`、`/article/123`、`/articles/KB-123` などから番号を判別します。サブドメインも使う場合は、そのホストを別の行に指定してください。異なる番号が複数ある場合や、これらの形式で番号を判別できないページは対象外です。

特定のURLに限定するときや、別形式の番号を扱うときは、パスまたはクエリの値に `{id}` を指定します。たとえば `https://example.org/kb?articleId={id}` は、同じホスト・パスの `articleId=123` と `articleNumber=123` に一致します。クエリの順番や追加パラメーターは問わず、テンプレートに含めた固定のクエリ項目は一致が必要です。対象KBを開き、フクロウをクリックして状態を確認してください。

拡張機能のパネルを開くと、インストール済みの版とLocal KBの配布版を比較します。更新があれば「最新版をダウンロード」が表示されます。更新時は、ZIPの中身を**現在Chromeが読み込んでいる同じフォルダ**に上書きし、`chrome://extensions/` の **Local KB Queue** で再読み込みします。同じフォルダを使うと既存の設定を引き継げます。

対象外のページと自動確認がオフのときは、グレーのフクロウを表示します。許可されたサイトでも、設定に沿ってKB番号を特定できるページだけをカラー表示し、照会します。Chromeの「サイトへのアクセス」で許可を見直せます。

緑の `✓` は取得済み、赤橙の `+` は未取得、青の時計は取得候補に登録済み、黄褐色の `↑` は新しい更新あり、紫の `↻` は再取得待ちです。`?` は更新日時を比較できない状態、`!` は照会・追記エラーです。APIに接続できない場合は追記しません。

### Chromeで閲覧した本文を直接登録する

UbuntuのLocal KBを先に更新します。拡張機能の設定で「タイトルと本文も直接登録」を選び、対象ページの記事コンテナーを1つだけ選ぶ **本文のCSSセレクター**（例 `article`）を指定します。製品名や更新日時は必要に応じて各セレクターを設定してください。製品セレクターが未指定または一致なしの場合、更新前に登録されていた製品名を引き継ぎます。更新を自動検出するには更新日時のセレクターが必要です。

自動連携を有効にした状態で対象KBを開くと、拡張機能は未取得・更新ありの記事の可視テキストをLocal KBの `POST /api/v1/extension/capture` に送信します。タイトルと本文は別項目です。ナビゲーション、サイドバー、フォーム、非表示要素を本文から除外し、見出しや段落は改行で区切ります。サイト独自の操作欄が記事内に残るときは「本文内で除外する要素のCSSセレクター」に指定してください。

登録結果はフクロウのツールチップやポップアップで確認できます。Local KBは既存の履歴付き取り込み処理で保存し、取り込み済みの依頼を共有キューから整理します。初回登録と更新版はKBの詳細・変更履歴で確認できます。添付ファイルのダウンロードはありません。

番号のみのモードでは本文を送信せず、従来どおり `pending-kb.txt` を使用します。既存プロファイルは上書き更新後も選択済みのモードを引き継ぎます。モード設定がない旧プロファイルは番号のみを引き継ぎます。共有キュートークンを持つクライアントは直接登録APIも利用できます。

### Chrome拡張で連携できないとき

1. フクロウのポップアップで「Local KBを開く」を押し、設定した接続先がブラウザから開くことを確認します。
2. 拡張の設定で「デバッグモードを有効にする」をオンにして保存します。対象KBを開き、ポップアップの「再確認」→「デバッグ情報」を開きます。
3. `extract` の `matches` が1で、`code` が `ok` なら本文抽出に成功しています。`missing_body` や `multiple_bodies` の場合は、本文のCSSセレクターを見直してください。`error` にHTTP `401` があれば共有キューのトークンを確認します。
4. 「ログをコピー」で、そのタブの直近の照会・抽出・送信結果を共有できます。ログにはステータスや文字数を記録し、本文・URL・トークン・ニックネームは含めません。デバッグモードは既定でオフで、無効化すると診断ログを消去します。

### macOS・Linuxで端末のファイルに追記する場合

共有キューを使う場合はWindowsと同じ手順です。端末自身の `.txt` に追記する場合のみ、Chromeを使うmacOS・Linux端末にPython 3を用意し、次を実行してください。

```sh
python3 chrome-extension/native_host.py --install <拡張機能ID>
```

拡張機能IDは `chrome://extensions/` で **Local KB Queue** に表示される、Chromeが拡張機能を識別する文字列です。ヘルパーはこのIDの拡張機能からの接続を許可します。拡張設定では共有キューのトークンを空欄にし、ローカル追記先に `.txt` の絶対パスを指定してください。ヘルパーを別の場所に移した場合は再登録します。ローカル追記用のヘルパーはWindows非対応です。

### 取り込み済み一覧API

[取り込み済みKB一覧APIの使い方](docs/INVENTORY_API.md)に、ページ送り・番号照会・更新比較のコマンドとJSON例をまとめています。

`GET /api/v1/inventory` は、現行版のKB番号・更新日時・取得日時をKB番号順（文字列順）で返します。既定100件、最大500件です。`next_after` が返ったら、次のリクエストに `after` として指定します。`?number=123` を指定すると、その番号の取り込み済み状態と、該当する場合は同じメタデータを返します。KB側の更新日時は `updated_raw` に原値、タイムゾーンが確定している場合は `updated_at` にUTC値を返します。

番号を指定した応答には、`status` として `imported`、`missing`、`queued`、`update_available`、`update_queued`、`update_unknown` のいずれかが含まれます。更新の比較には、`number` と一緒にページ上の更新日時を `source_updated` で指定します。この照会はキューへ追記しません。

ツールバーのアイコンにマウスを合わせるとステータスがテキストで表示されます。クリックすると、KB番号と状態、保存版の更新日時やエラー詳細を表示するパネルが開きます。パネルから「再確認」や「設定」を選べます。

### 複数人で未取り込み番号を集める

サーバーの `.env` に `VKI_SHARED_QUEUE_TOKEN` を設定してWebサービスを再作成すると、`POST /api/v1/queue` が有効になります。十分に長いランダムなトークンを使用し、利用者の拡張機能で「Local KBのURL」と「共有キューのトークン」を設定してください。共有キューではローカルヘルパーの登録と端末ごとの追記先指定は不要です。トークンを送る接続にはHTTPSか信頼できるVPNを使ってください。

APIは `Authorization: Bearer <token>` とJSON本文 `{"number":"123"}` を受け取り、`queued`（追記）、`pending`（キューにあり）、`imported`（すでに取り込み済み）を返します。サーバーはDB保存ディレクトリの `pending-kb.txt` に1行1番号で追記します。Importerは走査後、取り込み済みになった番号を同じロックで保護しながらキューから取り除きます。ファイルサーバーで共有する場合は、利用者と取得処理には読み取り権限を付与してください。共有ファイルの変更はLocal KBに集約してください。

### 更新されたKBを再取得する

共有キューを設定したうえで、拡張機能の「ページの更新日時を示すCSSセレクター」に、対象ページの更新日時の要素を1つだけ選ぶセレクターを指定します（例 `time[data-kb-updated]`）。保存時に対象サイトへのアクセスも許可してください。要素の `datetime` 属性、または日付だけの表示テキストを読み取ります。対応形式はオフセット付きのISO 8601と `MM-DD-YYYY HH:mm` です。後者はUbuntuの `.env` の `VKI_DISPLAY_TZ` で解釈します。未設定または比較不能なら自動追記しません。

拡張機能は `POST /api/v1/queue` に `{"number":"123","updated_at":"2026-01-02T12:00:00Z"}` を送り、サーバーが現行版の更新日時と比較します。新しい更新の追記は `refresh_queued`、すでに依頼済みの更新は `refresh_pending`、日時を比較できない場合は `not_comparable` です。

テキスト形式は1行1番号のままです。**異なる更新では同じ番号が別の行に現れます。** 再取得依頼は、依頼した日時以上の版が取り込まれたときに解消されます。更新日時を比較できない依頼はキューに残ります。

取得処理は毎回 `pending-kb.txt` を開き直し、残っている番号を処理してください。取り込み後に行が詰まるため、前回の行番号やバイト位置からの再開は使えません。1回の実行内では同じ番号をまとめられます。ファイルはLocal KBが管理し、取得処理は取得できたJSONを `incoming` に置きます。

#### Web画面から本文を取り込み直す

記事詳細または検索のプレビューで「再取得」を選び、共有キューのトークンで依頼します。トップ画面の「Chromeで再取得するKB」に表示された原文リンクを、本文取得モードに設定した拡張機能のあるChromeで開いてください。拡張機能の「本文を再取得」から、その場で取り込み直すこともできます。同じKBの依頼は一つにまとまり、正常に取り込まれるか、同じ内容を確認すると一覧から消えます。既存版の更新日時を確認できない場合は上書きせず、依頼を維持します。

サーバーを更新する際は [既存環境のDBマイグレーション](#既存環境のdbマイグレーション) を参照してください。記事タイトルは記事見出しを優先して取得します。サイト共通のタイトルだけが見つかった場合は登録を見送ります。すでに誤ったタイトルで保存したKBは、拡張機能を最新版へ更新してから取り込み直してください。

#### 本文から関連KBをキューに追加

共有キュー用の `VKI_SHARED_QUEUE_TOKEN` を設定している場合、Importerは取り込み後にKB本文を確認し、未取得の関連KBをChrome拡張と同じ `pending-kb.txt` に1行1番号で追加します。初回の走査では登録済み記事の最新版も確認します。

本文の `KB 123`、`Article ID: 123`、`関連KB: 123, 456` のような明示的な記載と、参照元と同じホストのKBリンクを対象とします。普段の数値、記事自身の番号、取り込み済み・キュー登録済みの番号は追加対象外です。参照元の記事版はSQLiteに記録します。

無効にする場合は `.env` に `VKI_QUEUE_RELATED_KBS=0` を追加してください。共有キュー用トークンを設定せず、Importerの自動追加だけを使う場合は `VKI_QUEUE_RELATED_KBS=1` を指定します。設定変更後は `sudo docker compose up -d --build` で適用します。

### Chrome通知の履歴と登録経路

共有キューAPIは、KB番号、受付日時、接続元IP、拡張機能のインストールIDとバージョン、受付結果を記録します。インストールIDはChromeプロファイル内に保持するランダムな識別子です。旧拡張や汎用APIクライアントではIDが空欄になる場合があります。IPはサーバーが直接観測した接続元です。プロキシやNAT経由の接続では、複数端末が同じIPで記録される場合があります。クライアントが送った転送ヘッダーは使用しません。

トップページの「Chromeの取得候補」は、Chrome拡張の依頼のうち、共有キューに残っている取得・再取得待ちのKB数です。「Chromeの直接登録・取得依頼」は、Chromeが初回登録したKBと、初回取り込み前に同じ番号でChromeから依頼があったKBを数えます。拡張で設定したニックネームは各通知時点の申告名として記録され、接続元IPに管理者が設定した名前とは別に表示されます。

IP付きの詳細履歴とニックネーム編集を有効にするには、共有キュートークンとは異なるランダムな値をUbuntu側の `.env` の `VKI_SOURCE_ADMIN_TOKEN` に設定してComposeを更新します。ダッシュボードの「KBの登録経路」→「通知履歴とIPニックネーム」で管理トークンを入力してください。IPを選択して名前を設定すると、同じIPの過去・今後の通知に表示されます。名前を空欄にして保存すると解除されます。管理トークンは信頼できるHTTPSまたはVPN経由で入力してください。
