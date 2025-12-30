# 15_tools

同期・変換ツール。

## 構成

- `gmail-fetcher/` - Gmail取得ツール
- `gdrive-converter/` - Google Drive同期・Markdown変換
- `slack-exporter/` - Slackログ取得ツール
- `sync-all.sh` - 全ツール一括実行

## 一括同期

```bash
./sync-all.sh
```

## cron自動化

```bash
crontab -e
```

```cron
# 毎時0分に全ツール同期
0 * * * * /Users/watanabe/contexts/1_ports/15_tools/sync-all.sh >> /Users/watanabe/contexts/1_ports/15_tools/sync.log 2>&1
```

## 事前設定

各ツールの初回セットアップが必要:

1. **slack-exporter**: `.env` にSLACK_BOT_TOKEN設定
2. **gmail-fetcher**: `credentials.json` 配置、初回認証で`token.json`生成
3. **gdrive-converter**: `rclone config` でgdrive設定
