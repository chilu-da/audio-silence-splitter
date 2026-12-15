"""
別スレッドで重い処理を実行する仕組み。
画面が固まらないように、音声分析や保存を裏側で動かす。
"""

from PyQt5.QtCore import QThread, pyqtSignal
import sounddevice as sd
import numpy as np


class AnalysisWorker(QThread):
    """音声の読み込み→分析→区間検出を裏側で実行する"""

    # 画面への通知用
    progress = pyqtSignal(int, str)   # (進捗%, メッセージ)
    finished = pyqtSignal(object)     # 完了時に結果を渡す
    error = pyqtSignal(str)           # エラー時にメッセージを渡す

    def __init__(self, processor, file_path, multiplier=1.5):
        super().__init__()
        self.processor = processor
        self.file_path = file_path
        self.multiplier = multiplier

    def run(self):
        try:
            cb = lambda pct, msg: self.progress.emit(pct, msg)

            self.processor.load_audio(self.file_path, progress_cb=cb)
            self.processor.compute_rms(progress_cb=cb)
            self.processor.compute_threshold(self.multiplier)
            segments = self.processor.detect_segments(progress_cb=cb)

            self.progress.emit(100, "分析完了")
            self.finished.emit(segments)

        except Exception as e:
            self.error.emit(str(e))


class ResegmentWorker(QThread):
    """閾値変更時に区間だけ再計算する（音声の再読み込みはしない）"""

    finished = pyqtSignal(object)
    error = pyqtSignal(str)

    def __init__(self, processor, multiplier=1.5):
        super().__init__()
        self.processor = processor
        self.multiplier = multiplier

    def run(self):
        try:
            self.processor.compute_threshold(self.multiplier)
            segments = self.processor.detect_segments()
            self.finished.emit(segments)
        except Exception as e:
            self.error.emit(str(e))


class SaveWorker(QThread):
    """ファイル保存を裏側で実行する"""

    progress = pyqtSignal(int, str)
    finished = pyqtSignal()
    error = pyqtSignal(str)
    validation_error = pyqtSignal(object)  # 名前が空の行番号リスト

    def __init__(self, processor, segments_info, output_dir):
        super().__init__()
        self.processor = processor
        self.segments_info = segments_info
        self.output_dir = output_dir

    def run(self):
        try:
            cb = lambda pct, msg: self.progress.emit(pct, msg)
            errors = self.processor.save_segments(
                self.segments_info, self.output_dir, progress_cb=cb
            )
            if errors:
                self.validation_error.emit(errors)
            else:
                self.finished.emit()
        except Exception as e:
            self.error.emit(str(e))


class PlaybackWorker(QThread):
    """音声の再生を裏側で実行する（画面が固まらないように）"""

    finished = pyqtSignal()

    def __init__(self, audio_data, sr):
        super().__init__()
        self.audio_data = audio_data
        self.sr = sr

    def run(self):
        try:
            sd.play(self.audio_data, self.sr)
            sd.wait()
        except Exception:
            pass
        finally:
            self.finished.emit()

    def stop(self):
        """再生を止める"""
        try:
            sd.stop()
        except Exception:
            pass
