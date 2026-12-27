# KBのAI分析とレビュー

Local KBは、指定したKBの版から分析用データと回答Schemaを生成し、AIから戻った回答JSONを検証して保存します。AIの実行は利用者またはAPIクライアントが担当します。Local KBは本文をAIサービスに自動送信しません。

## Ubuntuの設定

Composeの `.env` に異なるトークンを指定し、`docker compose up -d --build` で反映します。共有キュー用のトークンとも分けてください。

| 設定 | 権限 |
| --- | --- |
| `VKI_ANALYSIS_TOKEN` | 分析用データの取得とAI回答の登録。外部実行処理にはこちらを渡します。 |
| `VKI_ANALYSIS_REVIEW_TOKEN` | 上記に加えて、項目の確認・修正と分類候補の管理。 |

分析結果の読み取りは記事詳細と同じアクセス範囲です。トークンを送る接続はHTTPSまたは信頼できるVPNを使い、KB本文は組織で利用を許可されたAI環境にだけ渡してください。

## APIでAIと連携する

以下の `123` は架空のKB番号です。環境変数 `LOCAL_KB_URL` と `VKI_ANALYSIS_TOKEN` は実行環境に設定してください。

~~~sh
curl -fsS -H "Authorization: Bearer $VKI_ANALYSIS_TOKEN" "$LOCAL_KB_URL/api/v1/articles/123/analysis-kit" -o analysis-kit.json
~~~

`GET /api/v1/articles/{number}/analysis-kit` は、`prompt`、`prompt_revision`、対象版の記事とセクションを含む `input`、JSON Schemaの `response_schema`、コピペ用の `prompt_text`、回答の `submit_path` を返します。構造化出力に対応したAIには、指示と入力データ、回答Schemaを個別に渡せます。`?version=<版ID>` を付ければ過去版を指定できます。

画面からコピーする `prompt_text` は、KB番号、記事、必要な差分と、次のようなテキストの書き方を含みます。版ID・差分ID・セクションIDはAIに渡しません。内部スキーマを使う既存の連携向けに、レスポンスには `input` と `response_schema` も残しています。

~~~text
KB: 123
概要: 更新前の確認事項を案内する記事。
検索補助: 更新前チェック；更新タイムアウト
重要度: 高
変更: 更新前の確認事項が追加された。
対象: 対象版を更新する運用担当者
注目理由: 更新を進める判断に関わるため。
根拠: Verify the current backup before upgrading.
~~~

KB番号が一致し、短い根拠が対象版の原文または今回の差分に見つかる場合に取り込みます。それ以外は回答全体を拒否します。更新を「高」にするには差分との一致も必要です。根拠が本文にだけ見つかった場合は概要などを保存し、「高」への反映を見送ります。既存ルールが付けた「高」は取り消しません。

テキストをAPIから取り込む場合は `Content-Type: text/plain` で、キット取得時の対象版をURLの `version` に指定します。画面では開いている記事の版を自動で指定します。保存済みのJSON回答や従来のJSON入力も引き続き使えます。

`X-Analysis-Model` は任意です。受付結果は `analysis_id`、`validation_status`、`duplicate` を返します。同じ対象版・プロンプト版・モデル・回答の再送は重複登録しません。Schemaや引用の不一致はHTTP `422` を返し、保存しません。不正なJSONは `400`、トークンの不足は `401`、対象がない場合は `404` です。

### 回答のJSONが壊れていた場合

回答オブジェクトを囲む単独のMarkdownコードブロック、UTF-8 BOM、配列・オブジェクトの末尾カンマ、文字列内の生の改行・タブ、および文字列の外にある行末のバックスラッシュは、値を変えずに読み取れます。単独行の原文引用（\`quote\`）に未エスケープの二重引用符が対で含まれ、境界が明確な場合は、その引用符も文字として保持します。受付応答の `normalizations` に適用した補正が入ります。UIから回答を貼り付けたときも、APIに直接送ったときも同じ処理です。

不正なエスケープ、閉じていない引用符、途中で切れた回答、重複キーなどは保存しません。この場合はHTTP `400` と `error: "invalid_analysis_json"` を返し、位置を特定できる場合は、送ったテキストに対する1始まりの `line` と `column` を返します。記事詳細の「AI分析」では、入力を保持したままエラーとAI用の修復依頼を表示します。構文を補正できた場合も、Schemaと原文引用の検証は通常どおりです。

`GET /api/v1/articles/{number}/analysis` は、対象版の分析一覧と分析結果、AI原回答、修正後の値、項目別の確認状態を返します。`version` と `id` で過去版や過去の分析を選べます。

## 互換用JSONの回答仕様

Schema 1.3のルートの必須項目は `schema_version`、`prompt_revision`、`article_version_id`、`attention_event_id`、`fields` です。版IDと変更IDはキットのスキーマ通りに返します。変更がない場合は `attention_event_id` に `null` を返します。 `fields.summary` のみ必須で、`search_terms` と `attention` は裏付けがある場合だけ記載します。登録したAI概要と検索補助語は自動検索で原文候補がない場合とハイブリッド検索で利用されます。分析日時はサーバーの受付日時です。以下は旧形式にも含まれる状態の説明です。

| 状態 | 値と根拠 |
| --- | --- |
| `unknown` / `not_applicable` | 値と出所は `null`、根拠は空配列。 |
| `explicit_none` | 原文で「なし」と明記された場合。値は `null`、原文の根拠を付けます。 |
| `known` | 値、出所（`explicit` または `inferred`）、セクションIDと原文引用を付けます。 |

記事種別・製品・コンポーネント・機能・技術カテゴリはそれぞれ複数選択できます。既存カテゴリはIDで指定し、新しい分類は候補欄に入れます。CVE/VMSAは複数件を保持し、主対象・関連・言及を区別します。各番号を含む引用を付けてください。

### 記事の重要度（Schema 1.1）

`fields.importance` は「見落とすと判断や対応がどれだけ変わるか」の評価です。障害発生時の影響度 `impact` や再現性 `reproducibility` とは別に保持します。`known` の場合は `level`（`critical` / `high` / `medium` / `low`）、1件以上の `reason_codes`、判断理由 `rationale`、根拠の引用が必要です。根拠がなければ `unknown` にします。

重大で再現しやすい障害は高評価の候補です。サポートポリシーの変更、EOL、契約条件、移行期限が運用上の判断を変える記事も、障害の記載がなくても高評価の候補になります。記事詳細では重要度・複数の理由・説明をレビューできます。現行画面で新しく取得するキットでは、記事全般の重要度に代わって、今回の新着・更新を確認すべき理由を判定します。既存の結果は引き続き表示・再送できます。

## 人による確認と分類管理

記事詳細の「AI分析」でデータ取得と回答の貼り付けができ、項目ごとに「確認済み」「誤りあり」「修正済み」を記録できます。修正後もAIの原回答を保持します。形式・引用の検証は、人による確認とは別です。

`POST /api/v1/articles/{number}/analysis/review` の本文は `analysis_id`、`field`、`status`、`note`、`base_review_id`、`replacement` です。`status` は `confirmed`、`incorrect`、`corrected`。`base_review_id` は読み取った項目の `review.id`、未確認なら `null` です。他のレビューが先に保存された場合はHTTP `409` になります。修正時の `replacement` は当該項目と同じ形で、人の訂正には `origin: "human"` を指定でき、根拠配列を空にできます。誤りの指摘と修正には理由が必要です。

分類候補は記事詳細で登録・既存カテゴリへの統合・却下ができます。承認しても過去の分析は書き換わりません。既存の結果に付与する場合は項目をレビューして修正します。`GET /api/v1/analysis/categories` で台帳を取得でき、レビュートークン付きの `POST` で管理できます。例えば `{"action":"add","category_id":"feature.example","axis":"features","label":"Example Feature","aliases":["Example"]}` で事前登録できます。候補処理の `action` は `accept` / `merge` / `reject` で、`candidate_id` を指定します。登録・統合時は新規または既存の `category_id` も渡します。
