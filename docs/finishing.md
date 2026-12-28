# 撮影後の仕上げ

1本の編集表は24fpsで最大180秒、48カットです。音声は48 kHzステレオ。まず [編集表](render.md) と [場所の作り方](location.md) を確認します。出力ごとに新しいパスを指定し、手元の素材と試写版はリポジトリの外に保管してください。

## 環境

```sh
python3 render/doctor.py --out ../health
```

`doctor.json` の `status` が `ok` であれば、H.264/AACの1秒の書き出しと読み戻しが完了しています。`studio_filters` は追加の色・合成・カメラ用フィルター、`optional.minterpolate` はFFmpeg補間です。`stage_modules_found` と `neural_modules_found` はライブラリの検出結果で、モデルやメモリー、利用枠までは検査しません。クラウド上でCPUを使う場合、先に数秒を試してください。必要な時間は画素数、コマ数、レイヤー数などで変わります。

| 機能 | 追加の準備 |
| --- | --- |
| 編集・試写HTML・カット表・技術検査 | Python 3.9以降、FFmpeg と ffprobe。動作確認はFFmpeg 7.1.5 |
| 絵コンテの一括処理、開発テスト | Node.js 22以降。npmの追加導入は不要 |
| 無地背景の差し替え | NumPy と OpenCV。通常は `numpy`、`opencv-python-headless` |
| RIFEによる補間 | 上記2つと `ncnn`、下記のモデル2ファイル |
| 目盛り・コマ番号 | drawgrid、drawtext、フォント環境。コマ番号は環境によって省略されます |

## 曲を1本用意し、ガイドを分割する

```sh
python3 render/beats.py ../music.wav --out ../analysis
python3 render/beats.py ../music.wav --bpm 120 --zero 0 --shots 8 --bars 4 --out ../episode
```

1回目の `beats.json` は音の立ち上がりと一定テンポの候補です。耳で確認して半分・倍のテンポや頭の無音を補正します。テンポが大きく変わる曲では、区間ごとに手動の `frame` で合わせてください。`--zero` は最初の拍のフレーム番号で、冒頭のカットや音声の並べ替えはしません。

2回目はテンポを指定して4拍子のガイドを切り出します。全体用の `score.wav` と、分割した `guides/S01.wav` 以降、撮影表 `shots.json`、骨組みの `edit.json`、空の `clips` ができます。長さは絶対時間から丸めるため、1拍ずつ丸めたずれが積み重なりません。24fpsの1コマは48 kHzで2,000サンプルです。曲の長さが足りなければ処理を止めます。

| BPM | 小節数/カット | 本数 | 1本 | 完成 |
| --- | --- | --- | --- | --- |
| 96 | 4 | 7 | 10秒 | 70秒 |
| 120 | 4 | 8 | 8秒 | 64秒 |
| 160 | 4 | 11 | 6秒 | 66秒 |

`generation_seconds` は生成側に渡す整数秒、`use_frames` は実際に使う長さです。端数があるテンポでは余りを編集時に落とします。毎回の生成音をつなぐと音程や残響が変わり得るため、最後は連続した1本の許諾済み音源でミックスします。

## 動きと音の照合

```sh
python3 render/look.py ../episode/clips/S01.mp4 --at 24 48 96 --grid --out ../strips
python3 render/focus.py ../episode/clips/S01.mp4 --frames 192 --out ../framing
```

前後の連続写真でヒールが床に着く最初のコマ、跳ぶ直前の溜め、拍手の接触を読みます。`focus.py` は無地の背景と単独の被写体を想定し、`source.jpg` と `focus.json` で画面の端を確認します。顔・手・足を識別するモデルはありません。複雑な背景では撮影素材を直接確認してください。

`../episode/events.json` の例です。全クリップを置き、効果音も編集表の配下に用意します。

```json
{"max_change":0.15,"events":[
  {"shot":1,"source":25,"beat":3,"note":"右足の着地",
   "sound":{"file":"audio/step.wav","lead_ms":37.8,"gain_db":-12,"pan":0.1}},
  {"shot":1,"source":96,"frame":96,"note":"正面で止まる"}
]}
```

```sh
python3 render/sync.py ../episode/edit.json ../episode/events.json --out ../episode/aligned.json
python3 render/edit.py ../episode/aligned.json --validate
```

`shot` と曲全体の `beat` は1から。`source` は各カットの `in` を除いた素材内、`frame` は完成映像内で、いずれも0始まり・24fps換算です。`beat` と `frame` は片方だけ指定します。`offset` は拍からずらすコマ数です。`lead_ms` は音声ファイルの先頭から鳴らしたい瞬間までの時間で、正の値なら先に再生を始めます。

先頭と末尾を保ったまま、確認済みの動作を指定位置へ移します。120 BPMで最初の拍が0コマのとき、例の25コマ目は24へ移ります。既に速度指定済みの場合、時間が逆転する場合、速度の変化が既定の±15%を超える場合は止めます。新しい拍の選択や再撮影を優先します。生成した編集表は元の隣に新しい名前で保存してください。

## 背景の差し替え

```sh
python3 render/stage.py ../neutral.mp4 ../room.jpg --frames 240 --at 0 60 160 239 --out ../layered
```

左右端が各行とも十分空いた薄い灰色のスタジオを使います。白い服、髪の透け、靴の下、両手の広がりを比較画像で確認します。影は床面の輝度差を使います。元動画の欠けや、実際の床と合わないパースは直りません。出力は音なしの `stage.mp4` です。必要に応じて `--padding 112` で上下に背景を追加し、`--path camera.json` で背景の微動を指定します。例は `[[0,1,0.5,0.5],[95,1.06,0.52,0.48],[239,1,0.5,0.5]]` です。被写体との視差が不自然になる大移動は避けてください。

## 試写と修正

```sh
python3 render/edit.py ../episode/aligned.json --draft --monitor --portable --cache ../work-cache --out ../review01
python3 render/edit.py ../episode/edit-next.json --hd --cache ../work-cache --out ../master
```

`--monitor` は変更音の試聴用に24 kHzのステレオPCMを内蔵します。音源ごとに冒頭から必要部分まで入るため、使用区間外の音も含み得ます。埋め込む前の音声合計は40 MiB以内です。`--portable` は映像も内蔵し、単独で開けるHTMLを出します。MP4は96 MiB以内です。どちらも明示したときだけ有効です。HTMLやキャッシュを外部へ渡すときは収録音源と映像の権利も確認してください。

音は「変更音を試聴」で有効化します。Web Audioによる概算で、書き出しのピーク制御はかかりません。音量を下げて試してください。「変更表示」は倍率・位置・明るさ・彩度・コントラストの簡易表示です。画面外の画素、エフェクト、色温度、シャープ、最終の音は再レンダーで確認します。変更後は `edit-next.json` を元の編集表の隣へ戻します。ブラウザがない場合は編集表を直接更新します。

`--cache` は素材のハッシュ・編集内容・サイズ等が一致したカットを再利用します。音声は毎回計算します。作品ごとに別の非公開フォルダを使い、不要になったキャッシュは所有者の保管方針に従ってください。

## 30 / 48 / 60 / 120 / 240 fps

```sh
python3 render/rate.py ../master --fps 60 --engine ffmpeg --out ../motion60
python3 render/look.py ../motion60/final.mp4 --native --at 59 60 61 --out ../motion-check
```

出力先に `report.json` があるディレクトリを指定すればカット境界を読み込み、カットの間を補間しません。単体のMP4を使うときは切替フレームを元のfpsで `--cuts 48 96` のように指定します。1カットだけの映像に限って `--single` が使えます。元動画は9対16の固定フレームレート、音声と映像の開始が揃ったものを用意します。

FFmpegの `minterpolate` またはオプションのRIFEが使えます。RIFEは [nihui/rife-ncnn-vulkan の v4.6](https://github.com/nihui/rife-ncnn-vulkan/tree/a7532fc3f9f8f008cd6eecd6f2ffe2a9698e0cf7/models/rife-v4.6) の `flownet.param` と `flownet.bin` を使用します。入手時に利用条件を確認し、両方を同じフォルダに置いてください。ツールは自動取得せず読み込み前に照合します。CPUで縮小画像から動きを推定し、元サイズで画素を再配置します。

```sh
python3 render/rate.py ../master --fps 240 --engine rife --model ../model --proxy 640 --out ../slow240
python3 render/rate.py ../slow240 --fps 60 --engine native --out ../social60
```

`native` は整数比での間引きです。補間の履歴は残ります。上記の2行目の経路は既に高fps版がある場合に向きます。60fpsだけ必要な場合は直接変換してください。補間で実際の撮影枚数は増えません。手先、髪、文字、残像が崩れる場合は元のfpsを優先します。120・240fpsはスロー再生や再編集の素材用です。書き出しだけでは再生時間は変わりません。音声の同期もスロー化後に改めて確認してください。
