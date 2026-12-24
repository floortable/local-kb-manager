# 取り込み済みKB一覧API

`GET /api/v1/inventory` は、Local KBに正常に取り込まれた現行版のKB番号・更新日時・取得日時を返します。**一覧取得**と**KB番号での個別照会**に同じAPIを使います。照会による共有キューへの追記はありません。

例の `http://127.0.0.1:8080` は、実際にアクセスできるLocal KBのURLに置き換えてください。アプリ側の共有キュートークンや管理トークンは不要です。リバースプロキシで認証を設定している場合は、その認証に従います。

## 一覧を取得する

```sh
curl -fsS 'http://127.0.0.1:8080/api/v1/inventory?limit=1'
```

応答例です。

```json
{
  "items": [
    {
      "article_number": "123",
      "updated_raw": "01-02-2026 12:00",
      "updated_at": "2026-01-02T03:00:00.000000+00:00",
      "fetched_at": "2026-01-02T03:04:00.000000+00:00"
    }
  ],
  "next_after": "123"
}
```

| 項目 | 意味 |
| --- | --- |
| `article_number` | KB番号。先頭のゼロを保持できるよう、数字だけの文字列として扱います。 |
| `updated_raw` | 入力JSONの `updatedTime` の原値。記載されていない場合もあります。 |
| `updated_at` | Local KBで正規化済みのKB更新日時（ISO 8601、UTC）。タイムゾーン未設定や日時を解釈できない場合などは `null` です。 |
| `fetched_at` | 現行版を取得した日時（ISO 8601、UTC）。不明な場合は `null` です。KBの更新日時とは別です。 |
| `next_after` | 次のページのカーソル。最終ページでは `null` です。 |

`limit` は1〜500件で、既定は100件です。KB番号は**文字列順**で返ります。`next_after` が `null` になるまで、受け取った値をそのまま `after` に渡してください。

```sh
curl -fsS -G 'http://127.0.0.1:8080/api/v1/inventory' \
  --data-urlencode 'limit=1' \
  --data-urlencode 'after=123'
```

上の応答例は説明用です。実際には、`next_after` は返されたページの最後のKB番号で、次のページがある場合にだけ値が入ります。一覧の取得中もImporterは動くため、複数ページは同じ時点のスナップショットにはなりません。すでに通り過ぎた位置に登録された新しい番号も取得するには、次回は先頭から読み直してください。

## 1件のKBを照会する

```sh
curl -fsS 'http://127.0.0.1:8080/api/v1/inventory?number=123'
```

```json
{
  "article_number": "123",
  "imported": true,
  "item": {
    "article_number": "123",
    "updated_raw": "01-02-2026 12:00",
    "updated_at": "2026-01-02T03:00:00.000000+00:00",
    "fetched_at": "2026-01-02T03:04:00.000000+00:00"
  },
  "status": "imported"
}
```

取り込み済みの版がないKBもHTTP `200` で応答します。その場合、`imported` は `false`、`item` は `null`、`status` は `missing` または `queued` です。`number` と `after` の併用はできません。

## 参照先の更新日時と比較する

参照先で確認できた更新日時を、KB番号と一緒に `source_updated` で渡します。オフセット付きISO 8601を使うと、タイムゾーンの解釈が明確です。`MM-DD-YYYY HH:mm` 形式の場合は、サーバー側の `VKI_DISPLAY_TZ` を使います。

```sh
curl -fsS -G 'http://127.0.0.1:8080/api/v1/inventory' \
  --data-urlencode 'number=123' \
  --data-urlencode 'source_updated=2026-01-02T13:00:00+09:00'
```

| `status` | 意味 |
| --- | --- |
| `imported` | 取り込み済み。更新日時を指定した場合、参照先の版は保存版より新しくありません。 |
| `missing` | 未取り込み、取得依頼もありません。 |
| `queued` | 未取り込み、取得依頼済みです。 |
| `update_available` | 参照先の版が保存版より新しく、再取得依頼はまだありません。 |
| `update_queued` | 参照先の版と同じ、またはより新しい更新を再取得依頼済みです。 |
| `update_unknown` | 取り込み済みですが、日時の形式・タイムゾーン・欠損などにより比較できません。 |

クエリパラメーターが不正な場合はHTTP `400`、DB等を利用できない場合はHTTP `503` が返ります。これらを未取り込みとして扱わず、エラーとして再確認してください。再取得依頼の送り方は [共有キュー](../README.md#複数人で未取り込み番号を集める) を参照してください。
