# gmail-fetcher

Gmailからメールを取得して保存。

## セットアップ

### 1. Google Cloud Console設定

1. https://console.cloud.google.com/ にアクセス
2. プロジェクトを作成（または既存を選択）
3. 「APIとサービス」→「ライブラリ」→ Gmail API を有効化
4. 「APIとサービス」→「認証情報」→「認証情報を作成」→「OAuthクライアントID」
5. アプリケーションの種類: デスクトップアプリ
6. 作成後、JSONをダウンロード → `credentials.json` としてこのディレクトリに保存

### 2. 環境変数設定

```bash
cp .env.example .env
# 必要に応じて .env を編集
```

### 3. 初回認証

```bash
uv run fetch.py --dry-run
```

ブラウザが開くのでGoogleアカウントで認証。`token.json`が生成される。

## 使い方

```bash
# メールを取得（インクリメンタル）
uv run fetch.py

# Markdownに変換
uv run format.py

# dry-run（取得内容を確認）
uv run fetch.py --dry-run
```

## 環境変数

| 変数名 | 説明 | デフォルト |
|--------|------|-----------|
| `GMAIL_OUTPUT_ROOT` | 出力先ディレクトリ | `12_gmail` |
| `GMAIL_CREDENTIALS_PATH` | credentials.jsonのパス | `credentials.json` |
| `GMAIL_TOKEN_PATH` | token.jsonのパス | `token.json` |
| `GMAIL_REQUEST_DELAY` | リクエスト間隔（秒） | `0.05` |
| `GMAIL_BATCH_SIZE` | バッチサイズ | `50` |
| `GMAIL_BATCH_PAUSE` | バッチ間休止時間（秒） | `2.0` |
| `GMAIL_OLDEST_DAYS` | 初回取得時の遡り日数 | `365` |

## 出力構造

```
12_gmail/
├── raw/               # 取得したJSON（1メール1ファイル）
├── gmail.md           # Markdown変換済み
└── gmail_state.json   # インクリメンタル取得用の状態
```

## cron自動化

`15_tools/sync-all.sh` で他ツールと一括実行。詳細は `15_tools/README.md` を参照。
