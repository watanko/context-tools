# Backend Design

## Folder Structure
- `export.py`: Slack履歴を取得してJSONへ保存するエントリポイント。
- `format_logs.py`: JSONログをMarkdownに整形するスクリプト。
- `<SLACK_OUTPUT_ROOT>/<channel_name>__<channel_id>/`: チャンネル単位の出力ディレクトリ。
- `<SLACK_OUTPUT_ROOT>/<channel_name>__<channel_id>/raw/`: 生ログとロックファイルの格納場所。
- `docs/`: 設計方針・運用メモなどのドキュメント。

## Module Roles
- `export.py`: .env設定に基づきSlack APIから履歴とスレッド返信を取得し、差分取得の状態を更新する。
- `format_logs.py`: Slack APIでユーザー名・チャンネル名を解決し、読みやすいMarkdownへ整形する。

## Data Flow
- `slack_logs.json`: 取得済みの生ログ（スレッド返信含む）。
- `slack_export.lock`: 二重実行防止のロックファイル。
- `slack_state.json`: 直近の取得位置（latest_ts）を保持し、差分取得に利用する。
- `slack_logs.md`: Markdown整形後のログ。

## Technologies
- `slack-sdk`: Slack APIクライアント（conversations.history / conversations.replies）。
- `python-dotenv`: .envファイルの読み込み。
- `pydantic`: 環境変数の検証と設定モデル。
