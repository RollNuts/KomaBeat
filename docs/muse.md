# Muse から KomaBeat を使う

KomaBeat はローカルファイルを扱うOSSです。Museからは、PythonとFFmpegを実行できる非公開のクラウド作業領域でコマンドを呼びます。ブラウザ、個人のPC、常駐サーバーは不要です。Museへのログイン、動画生成、外部サービスへの接続、認証、定期実行、SNSへの投稿は含みません。利用環境の権限・空き容量・無料枠は個別に確認します。

## どこまで動くか確かめる

[GitHub](https://github.com/RollNuts/KomaBeat) の既知の版を展開し、プロジェクトとは別に置きます。PythonとFFmpegが動く場合、以下をそのまま渡せます。

```text
KomaBeat のルートで実行してください。ネット接続、課金、実素材の送信、投稿は行いません。
1. python3 render/doctor.py --out ../probe
2. doctor.json の status が ok で studio_filters が true なら、次の4行を実行してください。
python3 examples/demo.py --out ../demo
python3 render/location.py ../demo/set.json ../demo/route.json --out ../map
python3 render/sync.py ../demo/edit.json ../demo/events.json --out ../demo/aligned.json
python3 render/edit.py ../demo/aligned.json --draft --monitor --portable --out ../preview
3. 報告には、実行したコマンド、終了コード、report.json のコマ数・音量・映像と音の尺の差・警告、試写ファイルの場所を含めてください。
4. 実行や保存ができなければ、不足した機能と生成済みファイルだけを返してください。成功の推定は禁止です。
```

サンプルは4秒・96コマの検査映像で、音にはノイズを使います。再生時は音量を下げてください。オプションの `studio_filters` が一部なくても、対応した編集だけを利用できる場合があります。既存フォルダは上書きしません。

## 1回分の制作指示

以下は制作担当に渡すひな形です。日次の呼び出し元や公開権限は別途管理します。

```text
前回の実績を確認し、今日の候補を1本だけ作ってください。手元素材の権利、利用可能な予算、アカウントと公開範囲を取り違えないこと。

1. 前回の投稿IDと日時を記録。取得できる反応と数字だけで、前回の結果、変える箇所1点、維持する箇所、観測する指標を決める。データ不足はそのまま報告。
2. 参照する人物と衣装を正本で固定。1シーン1セット、1カット1カメラにする。位置、最後の支持脚、視線と次カットの最初の姿勢を合わせる。見せる動作の原因と結果を短い文で記述。
3. 許諾済みの1曲からガイドを分割し、連続した1曲を全体用に残す。生成が許可されている場合、まず1カットを試す。資料が不足したら撮影表と不足点を返す。別の人物や無許諾の曲を代用しない。
4. 冒頭・中間・末尾・接点の前後、すべての切り替えを確認。顔・衣装・指・靴・接地・影・目印・左右と照明を確認。崩れたカットだけを差し替える。拍と実動作を見て効果音を配置。修正回数と費用を記録。
5. 表情が読める表紙を選ぶ。媒体に合わせて個別に文案を用意。納品候補のMP4、検査結果、照合画像、改善メモを非公開の作業場所に出す。技術検査と権利確認・アカウントの承認を別に記録。媒体が要求する同意、開示、利用制限を守る。未承認なら保留。
```

[Muse Video 2の仕様](https://dev.meta.ai/docs/muse-video)は1回4〜30秒です。サービス、モデル、プランによって使える機能は変わります。例えば120 BPMで4小節ずつ8本に分けると64秒になります。1本ずつ作る場合の指示例です。参照の順番を必ず確認し、実際に音声を添付してそのまま使いたいときだけ最後の1行を単独で入れます。動画の継続生成では同じ指示が使えると仮定しません。

```text
Use @Image1 as the sole identity and wardrobe reference for the dancer.
Use @Image2 as the empty room in this exact camera angle. Keep the doorway at screen left.
One uninterrupted eight-second vertical shot, full body including shoes.
A heel tap, a small rebound and a second tap one beat later. Transfer weight before turning.
Hold the final stance with the left foot supporting the body. No cuts or mirrored set.
Copy the audio from @Audio1 as is.
```

生成結果での一致は保証されません。映像の音は編集時に自動では採用しません。動画の元音も使う場合は `audio` への登録が必要です。曲を二重に重ねないでください。

## 媒体へ渡す前の手順

```sh
python3 render/delivery.py ../master --form ../gate.json
python3 render/delivery.py ../master --approval ../gate.json --cover 24 --out ../packet
```

1行目は技術検査を再実行し、動画のSHA-256を含む空の確認票を作ります。2行目は確認票を埋めた後だけ実行します。

- `checks` は人物、動作、音、利用権、開示、独自性、文案を確認した項目だけ `true` にします。
- `posts` には対象媒体だけを残し、正しい `account`、実際の承認記録を識別する `approval_id`、文案 `caption` を記入します。ID欄は外部の承認システムを照合しません。アクセストークンや個人情報を入れないでください。
- 通常は `mode=social`。案件では `sponsored` と `paid_partnership=true` を組にします。`long_original` は非案件の60秒超のTikTok動画だけに使える内部区分で、収益化資格の確認機能はありません。
- `ai_label` は確認後に `required`、`not_required`、`already_applied` のいずれかを記入します。必要なラベルや広告表示は投稿側でも必ず処理してください。このツールはラベルを付けません。
- 3〜180秒、720×1280 または1080×1920、24/30/48/60fps、H.264、AACステレオ48kHzなど、制作時の共通条件を検査します。媒体の最新の投稿条件は投稿時にも確認してください。`--cover` は納品MP4の実フレーム番号です。

生成物は `final.mp4`、表紙候補の `cover-4x5.jpg`、媒体別の文案、`handoff.json` です。表紙設定の可否は投稿方法によって異なります。`prepared_only=true`、`publication=not_performed` のままです。実際の配信状態は投稿先で確認してください。

## 翌日と7日後の比較

```sh
python3 render/insights.py --template ../metrics.csv
python3 render/insights.py ../metrics.csv --platform instagram --account sample --post sample01 --window 24h --out ../day.json
python3 render/insights.py ../metrics.csv --window 7d --out ../week.json
```

雛形には実データがありません。1行を投稿1件の1計測時点として追記します。公開・計測日時は `2026-11-03T18:00:00+09:00` のように時差を含めます。`platform` は `instagram` / `tiktok` / `threads`、`kind` は `reel`、`video`、`text`、`image`、`carousel` のうち該当媒体にある形式、`traffic` は `organic` / `paid` / `sponsored` / `trial`。動画では `length_s` が必須です。取得できない指標は空欄にします。比率は0〜100で記載し、売上はこの投稿への帰属を確認した円金額に限定してください。

| 媒体 | 既定の主指標 | 次に見る数値 |
| --- | --- | --- |
| Instagram | リーチ1,000人あたりの新規フォロー | 保存、送信、プロフィール遷移、問い合わせ |
| TikTok | 1,000再生あたりの新規フォロー | 3秒残存率、完視聴率、視聴時間 |
| Threads | 1,000表示あたりの返信 | クリック、問い合わせ、成約 |

アカウント全体の増減を各動画のフォロー数に流用しません。24時間は22〜27時間、7日は162〜180時間の範囲で中心に最も近い行を使います。媒体、アカウント、形式、流入区分、尺の差が15%または1秒以内、60秒超かどうかをそろえ、過去7件までの中央値を比較します。既定で現投稿の分母が200未満、または主指標の比較対象が3件未満なら変更は保留。`--minimum` は運用上の閾値です。結果の `next_test` は検証案です。1か所だけ変えた比較を続け、他の条件も変わった回には因果を断定しません。

参考資料　[動画生成の手引き](https://dev.meta.ai/docs/skills/muse-video-2-guide.md)・[TikTok投稿仕様](https://developers.tiktok.com/docs/en/content-posting-api-media-requirements)・[TikTok Creator Rewards](https://support.tiktok.com/ja/business-and-creator/creator-rewards-program/how-is-the-creator-rewards-program-different-from-the-tiktok-creator-fund)・[MetaのAI表示](https://about.fb.com/news/2024/02/labeling-ai-generated-images-on-facebook-instagram-and-threads/)・[Threadsのインサイト](https://about.fb.com/news/2025/03/new-threads-features-more-personalized-experience-you-control/)
