# 音声自動分割

音声の波形を表示し、音量しきい値を使って区間を抽出するデスクトップアプリです。選択範囲の修正、試聴、WAV書き出しができます。

## 制作状況

開発版。波形表示、分割候補の検出、手動調整、再生、保存のコードがあります。

## 動作環境

Python 3.11。Windowsは仮想環境内の `python`、macOS/Linuxは同じく `python` で起動します。 PyQt5、PortAudio対応のオーディオ環境と FFmpeg が必要です。FFmpegはPATHに追加します。

## 実行方法

リポジトリ直下で実行します。Windowsではコマンド内の `.venv/bin/python` を `.venv\Scripts\python.exe` に読み替えてください。

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python main.py
```

## 制約と残作業

外部コマンドによる変換とオーディオデバイスを含む一巡の動作は未検証です。閾値の調整は入力素材ごとに行います。
