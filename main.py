"""
音声自動分割アプリ — メイン画面
音声ファイルを読み込み、無音部分で自動分割し、
各区間を手動で調整してwavファイルとして保存する。
"""

import sys
import os

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QSlider, QProgressBar, QTableWidget,
    QTableWidgetItem, QFileDialog, QMessageBox, QHeaderView,
    QAbstractItemView, QSplitter
)
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont, QColor

from audio_processor import AudioProcessor
from waveform_widget import WaveformWidget
from worker import AnalysisWorker, ResegmentWorker, SaveWorker, PlaybackWorker

# ─── 見た目の設定（暗い色合い） ───
DARK_STYLE = """
QMainWindow {
    background-color: #1e1e2e;
}
QWidget {
    background-color: #1e1e2e;
    color: #cdd6f4;
    font-size: 13px;
}
QPushButton {
    background-color: #45475a;
    color: #cdd6f4;
    border: 1px solid #585b70;
    border-radius: 6px;
    padding: 8px 16px;
    font-weight: bold;
    min-height: 20px;
}
QPushButton:hover {
    background-color: #585b70;
}
QPushButton:pressed {
    background-color: #313244;
}
QPushButton:disabled {
    background-color: #313244;
    color: #6c7086;
}
QPushButton[playButton="true"] {
    padding: 4px 12px;
    min-height: 16px;
    font-size: 12px;
}
QTableWidget {
    background-color: #181825;
    alternate-background-color: #1e1e2e;
    gridline-color: #313244;
    border: 1px solid #313244;
    border-radius: 6px;
    selection-background-color: #45475a;
}
QTableWidget::item {
    padding: 4px 8px;
}
QHeaderView::section {
    background-color: #313244;
    color: #cdd6f4;
    padding: 8px;
    border: none;
    border-right: 1px solid #45475a;
    font-weight: bold;
}
QSlider::groove:horizontal {
    height: 6px;
    background: #313244;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #89b4fa;
    width: 18px;
    height: 18px;
    margin: -6px 0;
    border-radius: 9px;
}
QSlider::sub-page:horizontal {
    background: #89b4fa;
    border-radius: 3px;
}
QProgressBar {
    background-color: #313244;
    border: none;
    border-radius: 4px;
    height: 22px;
    text-align: center;
    color: #cdd6f4;
    font-weight: bold;
}
QProgressBar::chunk {
    background-color: #89b4fa;
    border-radius: 4px;
}
QLabel {
    background: transparent;
    color: #cdd6f4;
}
QSplitter::handle {
    background: #313244;
    height: 3px;
}
"""


class MainWindow(QMainWindow):
    """アプリのメイン画面"""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("音声自動分割")
        self.setMinimumSize(900, 650)
        self.resize(1050, 750)

        # 内部データ
        self.processor = AudioProcessor()
        self.file_path = None
        self.output_dir = None
        self.segments = []      # [(開始秒, 終了秒), ...]
        self.seg_names = []     # 各区間の名前
        self.multiplier = 1.5   # 閾値の倍率
        self.is_playing = False
        self.is_processing = False

        # ワーカー（別スレッド）の参照を保持
        self._analysis_worker = None
        self._resegment_worker = None
        self._save_worker = None
        self._playback_worker = None

        # 閾値変更のデバウンス用
        self._slider_timer = QTimer()
        self._slider_timer.setSingleShot(True)
        self._slider_timer.setInterval(250)
        self._slider_timer.timeout.connect(self._do_resegment)

        self._build_ui()

    # ─── 画面の組み立て ───
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setSpacing(8)
        root.setContentsMargins(12, 12, 12, 12)

        # === 上段: ファイル選択・分析ボタン・進行状況 ===
        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        self.btn_select = QPushButton("📂 ファイル選択")
        self.btn_select.clicked.connect(self._on_select_file)
        top_row.addWidget(self.btn_select)

        self.lbl_file = QLabel("ファイル未選択")
        self.lbl_file.setStyleSheet("color: #a6adc8; font-size: 12px;")
        top_row.addWidget(self.lbl_file, 1)

        self.btn_analyze = QPushButton("▶ 分析開始")
        self.btn_analyze.setEnabled(False)
        self.btn_analyze.setStyleSheet(
            "QPushButton:enabled { background-color: #a6e3a1; color: #1e1e2e; }"
        )
        self.btn_analyze.clicked.connect(self._on_analyze)
        top_row.addWidget(self.btn_analyze)

        root.addLayout(top_row)

        # 進行状況バー
        self.progress = QProgressBar()
        self.progress.setValue(0)
        self.progress.setFormat("%p%  %v")
        self.progress.setVisible(False)
        root.addWidget(self.progress)

        # 状態メッセージ
        self.lbl_status = QLabel("")
        self.lbl_status.setStyleSheet("color: #a6adc8; font-size: 11px;")
        root.addWidget(self.lbl_status)

        # === 閾値スライダー ===
        slider_row = QHBoxLayout()
        slider_row.setSpacing(8)

        slider_row.addWidget(QLabel("閾値倍率:"))

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(5, 50)   # 0.5 ～ 5.0
        self.slider.setValue(15)       # 初期値 1.5
        self.slider.setEnabled(False)
        self.slider.valueChanged.connect(self._on_slider_changed)
        slider_row.addWidget(self.slider, 1)

        self.lbl_slider = QLabel("1.5x")
        self.lbl_slider.setMinimumWidth(40)
        slider_row.addWidget(self.lbl_slider)

        root.addLayout(slider_row)

        # === 波形表示 + テーブル（上下分割） ===
        splitter = QSplitter(Qt.Vertical)

        self.waveform = WaveformWidget()
        self.waveform.segments_changed.connect(self._on_segments_changed_from_waveform)
        splitter.addWidget(self.waveform)

        # テーブル
        self.table = QTableWidget()
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["#", "開始", "終了", "名前", "再生"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Fixed)
        self.table.setColumnWidth(0, 40)
        self.table.setColumnWidth(4, 60)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.cellChanged.connect(self._on_name_edited)
        splitter.addWidget(self.table)

        splitter.setSizes([400, 250])
        root.addWidget(splitter, 1)

        # === 下段: 保存 ===
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(8)

        self.btn_outdir = QPushButton("📁 保存先を選択")
        self.btn_outdir.clicked.connect(self._on_select_outdir)
        bottom_row.addWidget(self.btn_outdir)

        self.lbl_outdir = QLabel("未選択")
        self.lbl_outdir.setStyleSheet("color: #a6adc8; font-size: 12px;")
        bottom_row.addWidget(self.lbl_outdir, 1)

        self.btn_save = QPushButton("💾 一括保存")
        self.btn_save.setEnabled(False)
        self.btn_save.setStyleSheet(
            "QPushButton:enabled { background-color: #89b4fa; color: #1e1e2e; }"
        )
        self.btn_save.clicked.connect(self._on_save)
        bottom_row.addWidget(self.btn_save)

        root.addLayout(bottom_row)

    # ─── ファイル選択 ───
    def _on_select_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "音声ファイルを選択",
            "",
            "音声ファイル (*.wav *.mp3 *.m4a);;すべて (*.*)"
        )
        if path:
            self.file_path = path
            name = os.path.basename(path)
            self.lbl_file.setText(name)
            self.lbl_file.setStyleSheet("color: #cdd6f4; font-size: 12px;")
            self.btn_analyze.setEnabled(True)

    # ─── 分析開始 ───
    def _on_analyze(self):
        if not self.file_path or self.is_processing:
            return

        self._set_processing(True)
        self.progress.setVisible(True)
        self.progress.setValue(0)

        self._analysis_worker = AnalysisWorker(
            self.processor, self.file_path, self.multiplier
        )
        self._analysis_worker.progress.connect(self._on_progress)
        self._analysis_worker.finished.connect(self._on_analysis_done)
        self._analysis_worker.error.connect(self._on_error)
        self._analysis_worker.start()

    def _on_analysis_done(self, segments):
        """分析完了: 波形とテーブルを表示する"""
        self.segments = [list(s) for s in segments]
        self.seg_names = [str(i + 1) for i in range(len(segments))]

        # 波形を表示
        self.waveform.set_audio(self.processor.audio_data)
        self.waveform.set_segments(segments)

        # テーブルを更新
        self._update_table()

        # 閾値スライダーを有効化
        self.slider.setEnabled(True)

        self._set_processing(False)
        self.lbl_status.setText(
            f"{len(segments)}個の区間を検出しました"
        )

    # ─── 閾値スライダー ───
    def _on_slider_changed(self, value):
        self.multiplier = value / 10.0
        self.lbl_slider.setText(f"{self.multiplier:.1f}x")
        # デバウンス: 250ms待ってから再計算
        self._slider_timer.start()

    def _do_resegment(self):
        """閾値変更後の再分割（音声の再読み込みはしない）"""
        if self.processor.rms is None or self.is_processing:
            return

        self._set_processing(True)

        self._resegment_worker = ResegmentWorker(
            self.processor, self.multiplier
        )
        self._resegment_worker.finished.connect(self._on_resegment_done)
        self._resegment_worker.error.connect(self._on_error)
        self._resegment_worker.start()

    def _on_resegment_done(self, segments):
        """再分割完了"""
        old_names = dict(enumerate(self.seg_names))
        self.segments = [list(s) for s in segments]
        # 名前はリセット（区間数が変わるため）
        self.seg_names = [str(i + 1) for i in range(len(segments))]

        self.waveform.set_segments(segments)
        self._update_table()

        self._set_processing(False)
        self.lbl_status.setText(
            f"閾値変更: {len(segments)}個の区間を検出"
        )

    # ─── 波形からの区間変更 ───
    def _on_segments_changed_from_waveform(self, new_segments):
        """区切り線をドラッグ＆ドロップした後の確定更新"""
        self.segments = [list(s) for s in new_segments]
        # 名前の数が合っていれば維持、合わなければリセット
        while len(self.seg_names) < len(self.segments):
            self.seg_names.append(str(len(self.seg_names) + 1))
        self.seg_names = self.seg_names[:len(self.segments)]
        self._update_table()

    # ─── テーブル更新 ───
    def _update_table(self):
        """テーブルの中身を全部書き直す"""
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.segments))

        for i, (start, end) in enumerate(self.segments):
            # 番号
            num_item = QTableWidgetItem(str(i + 1))
            num_item.setFlags(Qt.ItemIsEnabled)
            num_item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(i, 0, num_item)

            # 開始時間
            start_item = QTableWidgetItem(f"{start:.3f}s")
            start_item.setFlags(Qt.ItemIsEnabled)
            start_item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(i, 1, start_item)

            # 終了時間
            end_item = QTableWidgetItem(f"{end:.3f}s")
            end_item.setFlags(Qt.ItemIsEnabled)
            end_item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(i, 2, end_item)

            # 名前（編集可能）
            name = self.seg_names[i] if i < len(self.seg_names) else str(i + 1)
            name_item = QTableWidgetItem(name)
            name_item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(i, 3, name_item)

            # 再生ボタン
            btn = QPushButton("▶")
            btn.setProperty("playButton", True)
            btn.setStyleSheet(
                "QPushButton { background-color: #45475a; border-radius: 4px; "
                "padding: 2px 8px; font-size: 14px; }"
                "QPushButton:hover { background-color: #585b70; }"
                "QPushButton:disabled { color: #6c7086; }"
            )
            btn.clicked.connect(lambda checked, idx=i: self._on_play(idx))
            self.table.setCellWidget(i, 4, btn)

        self.table.blockSignals(False)

        # 保存ボタンの有効化
        self.btn_save.setEnabled(
            len(self.segments) > 0 and self.output_dir is not None
        )

    # ─── テーブルの名前編集 ───
    def _on_name_edited(self, row, col):
        if col != 3:
            return
        item = self.table.item(row, col)
        if item and row < len(self.seg_names):
            self.seg_names[row] = item.text()

    # ─── 再生 ───
    def _on_play(self, index):
        if self.is_playing or index >= len(self.segments):
            return

        start, end = self.segments[index]
        audio = self.processor.get_segment_audio(start, end, fade_ms=5)

        self._set_playing(True, index)

        self._playback_worker = PlaybackWorker(audio, self.processor.sr)
        self._playback_worker.finished.connect(
            lambda: self._set_playing(False, index)
        )
        self._playback_worker.start()

    def _set_playing(self, playing, highlight_index=-1):
        """再生状態を切り替える"""
        self.is_playing = playing
        self.waveform.set_editing_locked(playing)

        # すべての再生ボタンを有効/無効にする
        for row in range(self.table.rowCount()):
            btn = self.table.cellWidget(row, 4)
            if btn:
                btn.setEnabled(not playing)

        # テーブルの名前欄の編集可否
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 3)
            if item:
                if playing:
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                else:
                    item.setFlags(item.flags() | Qt.ItemIsEditable)

        # 波形の強調表示
        if playing and highlight_index >= 0:
            self.waveform.highlight_segment(highlight_index)
        else:
            self.waveform.clear_highlight()

    # ─── 保存先選択 ───
    def _on_select_outdir(self):
        path = QFileDialog.getExistingDirectory(self, "保存先フォルダを選択")
        if path:
            self.output_dir = path
            self.lbl_outdir.setText(path)
            self.lbl_outdir.setStyleSheet("color: #cdd6f4; font-size: 12px;")
            self.btn_save.setEnabled(len(self.segments) > 0)

    # ─── 一括保存 ───
    def _on_save(self):
        if not self.output_dir or not self.segments or self.is_processing:
            return

        # 名前の検証（空チェック）
        for i, name in enumerate(self.seg_names):
            sanitized = self.processor.sanitize_filename(name)
            if not sanitized:
                self._mark_table_row_error(i)
                QMessageBox.warning(
                    self, "名前エラー",
                    f"{i + 1}番目の名前が空です。名前を入力してください。"
                )
                return

        self._set_processing(True)
        self.progress.setVisible(True)
        self.progress.setValue(0)

        segments_info = [
            (s[0], s[1], self.seg_names[i])
            for i, s in enumerate(self.segments)
        ]

        self._save_worker = SaveWorker(
            self.processor, segments_info, self.output_dir
        )
        self._save_worker.progress.connect(self._on_progress)
        self._save_worker.finished.connect(self._on_save_done)
        self._save_worker.validation_error.connect(self._on_save_validation_error)
        self._save_worker.error.connect(self._on_error)
        self._save_worker.start()

    def _on_save_done(self):
        self._set_processing(False)
        self.lbl_status.setText("保存が完了しました")
        QMessageBox.information(
            self, "完了",
            f"{len(self.segments)}個のファイルを保存しました。\n"
            f"保存先: {self.output_dir}"
        )

    def _on_save_validation_error(self, error_indices):
        self._set_processing(False)
        for idx in error_indices:
            self._mark_table_row_error(idx)
        QMessageBox.warning(
            self, "名前エラー",
            "名前が空の区間があります。名前を入力してください。"
        )

    def _mark_table_row_error(self, row):
        """テーブルの指定行を赤く表示する"""
        item = self.table.item(row, 3)
        if item:
            item.setBackground(QColor(243, 139, 168, 80))

    # ─── 共通処理 ───
    def _on_progress(self, pct, msg):
        self.progress.setValue(pct)
        self.lbl_status.setText(msg)

    def _on_error(self, msg):
        self._set_processing(False)
        QMessageBox.critical(self, "エラー", msg)

    def _set_processing(self, processing):
        """処理中の画面ロック/解除"""
        self.is_processing = processing
        self.btn_select.setEnabled(not processing)
        self.btn_analyze.setEnabled(not processing and self.file_path is not None)
        self.btn_save.setEnabled(
            not processing and len(self.segments) > 0
            and self.output_dir is not None
        )
        self.slider.setEnabled(
            not processing and self.processor.rms is not None
        )
        self.waveform.set_editing_locked(processing)

        if not processing:
            QTimer.singleShot(1500, lambda: self.progress.setVisible(False))


def main():
    app = QApplication(sys.argv)

    # 日本語フォントの設定
    font = QFont()
    font.setFamilies(["Segoe UI", "Yu Gothic UI", "Meiryo"])
    font.setPointSize(10)
    app.setFont(font)

    # 暗い色のテーマを適用
    app.setStyleSheet(DARK_STYLE)

    # ffmpegの存在確認
    if not AudioProcessor.check_ffmpeg():
        QMessageBox.critical(
            None, "起動エラー",
            "ffmpegが見つかりません。\n\n"
            "ffmpegをインストールして、パスを通してから\n"
            "もう一度起動してください。\n\n"
            "ダウンロード: https://ffmpeg.org/download.html"
        )
        sys.exit(1)

    window = MainWindow()
    window.show()

    sys.exit(app.exec_())


if __name__ == '__main__':
    main()
