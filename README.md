# deepl-translator

[![test](https://github.com/kenken-trpg/deepl-translator/actions/workflows/test.yml/badge.svg)](https://github.com/kenken-trpg/deepl-translator/actions/workflows/test.yml)

txt / docx / pdf からテキストを抽出し、意味の切れ目でチャンク分割して DeepL API で **英語・ドイツ語 → 日本語** に翻訳します。

> Extract text from txt/docx/pdf, split it at semantic boundaries, and translate English/German into Japanese with the DeepL API (CLI + Streamlit GUI).

## セットアップ
必要なもの: Python 3.11 以上、[uv](https://docs.astral.sh/uv/)、DeepL API キー（[DeepL API の登録ページ](https://www.deepl.com/pro-api)から取得。Free プランあり）。
```sh
uv sync --extra web
cp .env.example .env   # DEEPL_AUTH_KEY を記入（環境変数で直接指定してもよい）
```
Free キー（末尾 `:fx`）は `api-free.deepl.com`、それ以外は `api.deepl.com` を自動選択。

## CLI
```sh
uv run deepl-translate input.pdf -s EN -o out_ja.txt
uv run deepl-translate input.docx -s DE --bilingual -o out_ja.txt
uv run deepl-translate input.txt --dry-run          # API を呼ばず分割結果だけ確認
```

## 用語の統一
用語集（DeepL glossary）を使って翻訳する。TSV は `原語<TAB>訳語<TAB>備考`、`#` 行はコメント。翻訳ごとに作成し、終わったら削除します。
```sh
uv run deepl-translate input.pdf -s EN --glossary terms.tsv -o out_ja.txt
```
翻訳済みの訳文に置換ルールを当てる（API 不使用）。TSV は `誤<TAB>正<TAB>許容（カンマ区切り）<TAB>備考`。`誤` を `re:` で始めると正規表現になります。許容に挙げた語の中の `誤` は置換しません。
```sh
uv run deepl-postedit out_ja.txt -r rules.tsv -o out_ja_fixed.txt
uv run deepl-postedit out_ja.txt -r rules.tsv --check   # 件数だけ表示
```
用語データは `local/`（git 管理外）に置く想定です。

## 貼り付け整形
PDF からコピーした文章の不要な改行・行末ハイフネーションを除去（大文字始まりの独語複合語 `Max-\nPlanck` はハイフンを残す）。
```sh
pbpaste | uv run deepl-shape | pbcopy        # 整形してクリップボードへ
pbpaste | uv run deepl-shape --url           # DeepL Web 翻訳の URL を出力
pbpaste | uv run deepl-translate - -s EN     # 整形して API で翻訳
```
`pbpaste` / `pbcopy` は macOS のコマンドです。Linux では `xclip -o` / `xclip -selection clipboard` などに読み替えてください。

Web GUI では「貼り付け整形」タブ（コピー / DeepL Web で開く / API 翻訳）。

## Web GUI
```sh
uv run streamlit run app.py
```
> **注意**: GUI は手元での利用を想定しています。サーバー等で外部に公開すると、アクセスした誰もがあなたの API キーで翻訳でき、文字数クォータを消費されます。

## 分割の仕組み
1. **チャンク（既定 4000 字以下）**: 段落 > 文 > 節（`; : ,`）> 単語 の優先順で切る。
   次の段落が入り切らなければ 4000 字未満でもそこで閉じ、段落を途中で切らない。
   文分割は英独の略語（`Dr.` `e.g.` `z.B.` `usw.`）や独語の序数（`3. Mai`）を考慮。
2. **リクエスト**: チャンクを `text[]` として、JSON ボディ ≦ 120 KiB（128 KiB 上限に余裕）かつ 50 件以下にまとめて送信。
   429 / 5xx は指数バックオフで再試行。
3. **context 自動付与（既定 ON）**: 直前チャンク末尾の数文（最大 1000 字、文の途中から始めない）を DeepL の `context` に付けて境界の文脈切れを防ぐ。
   context はリクエスト単位のため ON 時は 1 チャンク 1 リクエスト。context は課金対象外。
   `--no-auto-context` で OFF にすると複数チャンクをまとめて送信。

## テスト
```sh
uv run pytest
```

## 謝辞
貼り付け整形機能は、論文翻訳支援アプリ [Shaper](https://dream-exp.net/shaper/) を参考にしました（実装は独自のものです）。

## ライセンス
[MIT](LICENSE)
