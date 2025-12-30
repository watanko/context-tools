# Slackログエクスポート

Slackチャンネルのメッセージ履歴を取得してJSONに保存し、人間が読みやすいMarkdownに整形します。
`.env` で設定し、複数チャンネルを直列で処理します。

## 前提
- Python 3.12+
- uv

## セットアップ
1. 依存関係をインストール
```
uv sync
```

2. `.env` を作成
```
SLACK_BOT_TOKEN=xoxb-...
SLACK_CHANNEL_ID=C12345678,C98765432
SLACK_OUTPUT_ROOT=output
SLACK_OLDEST_DAYS=365
SLACK_SLEEP_SECONDS=1.2
SLACK_CHANNEL_LABEL=general
```

## 環境変数
- `SLACK_BOT_TOKEN`: Botトークン。`channels:history` と `users:read` に加え、チャンネル名解決に `channels:read`（プライベートなら `groups:read`）が必要です。
- `SLACK_CHANNEL_ID`: 対象チャンネルID（カンマ区切りで複数指定可）。
- `SLACK_OUTPUT_ROOT`: 出力先ルート。`<SLACK_OUTPUT_ROOT>/<channel_name>__<channel_id>/` 配下に保存します。
- `SLACK_OLDEST_DAYS`: 初回取得の範囲（日数）。状態ファイルがない場合に使用します。
- `SLACK_SLEEP_SECONDS`: API呼び出し間の待機秒数。レート制限回避に利用します。
- `SLACK_CHANNEL_LABEL`: `slack_logs.md` の見出しに表示するチャンネル名（任意）。未指定なら実チャンネル名を使用します。

## 実行
```
uv run python export.py
uv run python format_logs.py
```

## 出力構成
- `<SLACK_OUTPUT_ROOT>/<channel_name>__<channel_id>/raw/slack_logs.json`: 生ログ。
- `<SLACK_OUTPUT_ROOT>/<channel_name>__<channel_id>/raw/slack_export.lock`: 二重実行防止のロック。
- `<SLACK_OUTPUT_ROOT>/<channel_name>__<channel_id>/slack_state.json`: 差分取得の状態。
- `<SLACK_OUTPUT_ROOT>/<channel_name>__<channel_id>/slack_logs.md`: Markdown整形後ログ。
- 既存ディレクトリがあれば `<channel_id>` の一致で再利用します（チャンネル名変更時も継続）。

## cron自動化

`15_tools/sync-all.sh` で他ツールと一括実行。詳細は `15_tools/README.md` を参照。

## ドキュメント
- `docs/backend-design.md`
- `docs/api-examples.md`
