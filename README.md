# 音声自動分割

長い録音を、音が途切れるところでまとめて切り分けるアプリです。波形を見ながら境目を動かし、区間ごとに試聴してWAVに書き出せます。

## 起動

Python 3.11とFFmpegが必要です。FFmpegにPATHを通してから、プロジェクトのフォルダで実行します。

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python main.py
```

Windowsでは `.venv/bin/python` の代わりに `.venv\Scripts\python.exe` を使います。

音声を開いたら、録音に合わせて無音のしきい値を調整してください。FFmpegを使う変換や、環境ごとの再生は未検証です。
