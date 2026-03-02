# 日本語記事 英訳ツール

Zenn の記事URLを入力するだけで、日本語の技術記事を英訳できるツールです。

## 必要なもの

- Python 3.10 以上
- Gemini API キー（[Google AI Studio](https://aistudio.google.com) で無料取得できます）

## セットアップ

```bash
# 1. リポジトリをダウンロード
git clone https://github.com/mihoyoneda/translation_tool.git
cd translation_tool

# 2. 必要なライブラリをインストール
pip install -r requirements.txt

# 3. サーバーを起動
uvicorn app:app --reload
```

## 使い方

1. ブラウザで `http://localhost:8000` を開く
2. 画面上部の **Gemini APIキー** 欄に自分のAPIキーを入力（初回のみ。ブラウザに保存されます）
3. ZennのURL（例: `https://zenn.dev/user/articles/slug`）を入力して「翻訳する」をクリック
4. 各セクションの英訳が表示されます
5. フィードバック欄に修正指示を書いて「改訂版を生成」すると、指示を反映した英訳に更新されます

## 注意事項

- APIキーはブラウザにのみ保存されます。サーバーには保存されません。
- `.env` ファイルなど秘密情報は `.gitignore` で保護されています。絶対にコミットしないでください。
