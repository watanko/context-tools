# gdrive-converter

Google Driveドキュメント（docx, xml, pdf）をMarkdownに変換。

---

## rclone（Google Drive同期）

### インストール

```bash
# macOS
brew install rclone

# 設定
rclone config
# n) New remote
# name> gdrive
# Storage> drive (Google Drive)
# client_id> (空でOK)
# client_secret> (空でOK)
# scope> 1 (Full access)
# service_account_file> (空でOK)
# Edit advanced config> n
# Use auto config> y
# ブラウザで認証
# Configure as team drive> n
```

### 同期コマンド

```bash
# 全体同期
rclone copy gdrive: ./1_ports/13_gdrive/raw \
  --max-size 50M \
  --exclude "*.{mp4,mov,avi,mkv,zip,tar.gz,iso,exe,dmg,pkg,mp3,wav}" \
  --progress

# 特定フォルダのみ
rclone copy "gdrive:仕事/プロジェクト" ./1_ports/13_gdrive/raw/プロジェクト --progress

# 差分確認（dry-run）
rclone copy gdrive: ./1_ports/13_gdrive/raw --dry-run
```

### オプション

| オプション | 説明 |
|-----------|------|
| `--progress` | 進捗表示 |
| `--dry-run` | 実行せず確認のみ |
| `--max-size 50M` | 50MB以上を除外 |
| `--exclude "*.mp4"` | パターン除外 |
| `--include "*.docx"` | パターンのみ含む |
| `--max-depth 2` | 階層制限 |
| `-v` | 詳細ログ |

### cron自動化

`15_tools/sync-all.sh` で他ツールと一括実行。詳細は `15_tools/README.md` を参照。

### 参考

- https://rclone.org/drive/
- https://rclone.org/filtering/

---

## セットアップ

```bash
cp .env.example .env
# 必要に応じて編集
```

## 使い方

```bash
# dry-run（確認のみ）
uv run convert.py --dry-run

# 実行
uv run convert.py
```

## 環境変数

| 変数 | デフォルト | 説明 |
|------|-----------|------|
| `GDRIVE_ROOT` | `1_ports/13_gdrive` | GDriveルートディレクトリ |
| `GDRIVE_FROM_RAW` | `true` | raw/から変換する |

## 動作

1. `raw/` 配下のプロジェクトディレクトリを走査
2. docx/xml/pdf を markdown に変換
3. `formatted/` に同じ構造で保存
