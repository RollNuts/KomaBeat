# GPT・Codexで保守する

## 変更を頼むとき

GitHubコネクタで対象リポジトリにアクセスできるGPT、またはリポジトリを開いたCodexに次の文を渡します。必要な権限は契約と接続設定に依存します。

```text
RollNuts/KomaBeat を保守してください。まず AGENTS.md と README.md を読み、
main の版と手元の差分を確認してください。
今回の目的は「ここに変更したい内容を記入」です。
再現用の合成データを作り、先に再現条件と合格条件を書き、変更をテストしてください。
python3 verify.py を実行し、変更ファイル、互換性、試験結果、実機で未確認の点を日本語で報告してください。
作業は専用ブランチで進め、依頼された場合だけPRを作成してください。
個人の作品、名称、アカウント、統計、リンク、鍵、素材入りHTMLは公開しないでください。
承認のないマージ、タグ付け、外部への投稿、課金、定期実行はしないでください。
```

障害報告には版、OS、PythonとFFmpegのバージョン、コマンドのオプション、再現条件、エラーの種類を記入します。パスや個別の素材名、公開前の映像などは伏せ、合成用の最小例で再現します。

## 主要ファイル

| 担当 | ファイル |
| --- | --- |
| 絵コンテ、版管理、開始画の検品 | `shotdesk.js`、`batch.cjs`、`editor.js`、`page.html`、`style.css` |
| 入力・検査・書き出し | `render/common.py`、`plan.py`、`edit.py`、`video.py`、`cache.py` |
| 拍・接触点・画角・背景 | `beats.py`、`sync.py`、`focus.py`、`location.py`、`scout.py`、`stage.py` |
| 試写・コマ送り・フレーム補間 | `review.py`、`review.html`、`look.py`、`rate.py`、`flow.py` |
| 環境確認・投稿用チェック・集計 | `doctor.py`、`delivery.py`、`insights.py` |

`render/` のファイルはスクリプトとして実行します。外部サービスへのトークンや認証情報は不要です。`shotdesk` は互換性維持のために残した旧名と形式名です。

## 動作確認

```sh
python3 verify.py
git diff --check
git diff --cached --check
git diff --cached --stat
```

1行目は Node のテスト、Pythonのテスト、空の絵コンテHTMLの一致、1秒の環境試験、生成した無記名の4秒映像を使った配置図・拍合わせ・試写・キャッシュ・投稿確認票・CSV作成までを検査します。テストファイルはテンポラリーディレクトリに作ります。依存のないオプション試験はスキップ表示になります。`--skip-html-rebuild` は空のHTMLとの比較だけを省略します。通常の検証では付けません。

```sh
node --test test.cjs review-test.cjs
python3 -m unittest discover -s render -p 'test*.py' -v
```

試写のJavaScriptテストは簡易DOMとオーディオクロックを使います。ブラウザの実再生は別途確認します。RIFEモデルはテスト・配布物に含めません。補間を変更した場合は、別途許諾済みの素材とモデルで境界、音の長さ、速い動きの残像を確かめます。

## リリース前

1. `git status --short` と `git diff --cached` を確認。公開するのは汎用コード、公開用の空のHTML、合成テスト、ドキュメント、ライセンスだけです。個人名やURLを含むローカル素材が混ざっていないことを確認します。
2. 絵コンテを変更した場合は `node batch.cjs blank ../blank-check.html` で空HTMLを生成し、差分を確認して `KomaBeat.html` を更新します。`bundle` 出力は制作専用です。
3. コミットした版を別の空フォルダに展開し、検証します。PRには実行環境、コマンド、未検証点、互換性への影響を書きます。承認後も対象のコミットとブランチ先端が一致することを確認してから反映します。
4. 制作側は使ったコミットを記録します。新しい版は作業中の作品と離して試し、結果が変われば以前の確認済み版に戻せる状態にします。旧版の削除や履歴の書き換えは必要ありません。

```sh
git rev-parse HEAD
git archive --format=zip --prefix=KomaBeat/ HEAD -o ../KomaBeat-OSS.zip
```
