"""
波形表示と区切り線の操作を担当する画面部品。
pyqtgraphで描画し、各区間をドラッグで調整できる。
"""

import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import pyqtSignal, Qt
from PyQt5.QtGui import QColor

from audio_processor import SR, HOP_LENGTH, TIME_PER_FRAME

# 表示用に間引く上限（これ以上は間引いて表示）
MAX_DISPLAY_POINTS = 200000

# 区間ごとの色（半透明、交互に使う）
REGION_COLORS = [
    QColor(137, 180, 250, 40),   # 青系
    QColor(166, 227, 161, 40),   # 緑系
]


class WaveformWidget(pg.PlotWidget):
    """
    波形を表示し、区間の区切り線をドラッグで調整できる部品。

    使い方:
        widget.set_audio(audio_data)
        widget.set_segments([(0.0, 0.5), (0.8, 1.2)])

    通知:
        segments_changed: 区切り線を離した時に、新しい区間リストを送る
        segment_clicked: 区間をクリックした時に、番号を送る
    """

    # ドロップ時（線を離した時）に新しい区間リストを通知
    segments_changed = pyqtSignal(list)
    # 区間をクリックした時にその番号を通知
    segment_clicked = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)

        # 見た目の設定
        self.setBackground('#11111b')
        self.showGrid(x=True, y=False, alpha=0.15)
        self.setLabel('bottom', '時間（秒）')
        self.setLabel('left', '振幅')
        self.setMouseEnabled(x=True, y=False)  # 横だけズーム可

        # 内部データ
        self._audio_data = None
        self._audio_duration = 0.0
        self._waveform_item = None
        self._regions = []          # LinearRegionItem のリスト
        self._segments = []         # [(開始秒, 終了秒), ...]
        self._dragging = False
        self._editing_locked = False  # 再生中などはTrue

    def set_audio(self, audio_data):
        """波形データを受け取って描画する"""
        self._audio_data = audio_data
        self._audio_duration = len(audio_data) / SR

        # 既存の波形を消す
        if self._waveform_item is not None:
            self.removeItem(self._waveform_item)

        # 長い音声は間引いて表示（見た目は変わらない）
        if len(audio_data) > MAX_DISPLAY_POINTS:
            factor = len(audio_data) // MAX_DISPLAY_POINTS
            display = audio_data[::factor]
            time_ax = np.arange(len(display)) * factor / SR
        else:
            display = audio_data
            time_ax = np.arange(len(display)) / SR

        # 波形を描く
        self._waveform_item = self.plot(
            time_ax, display,
            pen=pg.mkPen(color='#89b4fa', width=1)
        )

        # 表示範囲を全体に合わせる
        self.setXRange(0, self._audio_duration, padding=0.02)
        self.setYRange(-1.0, 1.0, padding=0.05)

    def set_segments(self, segments):
        """区間リストを受け取って、区切り領域を配置する"""
        # 古い領域を消す
        self._clear_regions()
        self._segments = list(segments)

        for i, (start, end) in enumerate(segments):
            color = REGION_COLORS[i % len(REGION_COLORS)]

            region = pg.LinearRegionItem(
                values=(start, end),
                brush=pg.mkBrush(color),
                pen=pg.mkPen(color='#f38ba8', width=2),
                movable=False,  # 領域全体の移動は禁止
            )

            # 左右の線は個別にドラッグ可能にする
            region.lines[0].setMovable(True)
            region.lines[1].setMovable(True)
            region.lines[0].setPen(pg.mkPen(color='#f38ba8', width=2))
            region.lines[1].setPen(pg.mkPen(color='#f38ba8', width=2))

            # ドラッグ中のハンドラ（フレームスナップ用）
            region.lines[0].sigPositionChanged.connect(
                lambda line, idx=i: self._on_line_dragging(idx, 'left')
            )
            region.lines[1].sigPositionChanged.connect(
                lambda line, idx=i: self._on_line_dragging(idx, 'right')
            )

            # ドロップ時（線を離した時）のハンドラ
            region.lines[0].sigPositionChangeFinished.connect(
                lambda line, idx=i: self._on_line_dropped(idx, 'left')
            )
            region.lines[1].sigPositionChangeFinished.connect(
                lambda line, idx=i: self._on_line_dropped(idx, 'right')
            )

            self.addItem(region)
            self._regions.append(region)

    def set_editing_locked(self, locked):
        """再生中などに線の操作を禁止/許可する"""
        self._editing_locked = locked
        for region in self._regions:
            region.lines[0].setMovable(not locked)
            region.lines[1].setMovable(not locked)

    def highlight_segment(self, index):
        """指定した区間を目立たせる"""
        for i, region in enumerate(self._regions):
            if i == index:
                region.setBrush(pg.mkBrush(QColor(250, 179, 135, 70)))
            else:
                color = REGION_COLORS[i % len(REGION_COLORS)]
                region.setBrush(pg.mkBrush(color))

    def clear_highlight(self):
        """すべての区間の色を元に戻す"""
        for i, region in enumerate(self._regions):
            color = REGION_COLORS[i % len(REGION_COLORS)]
            region.setBrush(pg.mkBrush(color))

    # ─── 内部処理 ───

    def _clear_regions(self):
        """すべての区切り領域を消す"""
        for region in self._regions:
            self.removeItem(region)
        self._regions.clear()

    def _snap(self, sec):
        """秒数をフレーム境界にスナップする"""
        frame = round(sec * SR / HOP_LENGTH)
        return frame * TIME_PER_FRAME

    def _on_line_dragging(self, seg_index, side):
        """ドラッグ中: 位置を制限するが、テーブルは更新しない"""
        if self._editing_locked:
            return

        region = self._regions[seg_index]
        left_val = region.lines[0].value()
        right_val = region.lines[1].value()

        # 最低幅: 50ms
        min_width = 0.05

        if side == 'left':
            # 前の区間の右端より左には行けない
            lower = 0.0
            if seg_index > 0:
                lower = self._regions[seg_index - 1].lines[1].value() + 0.001
            val = max(lower, left_val)
            val = min(val, right_val - min_width)
            val = self._snap(val)
            region.lines[0].setValue(val)

        elif side == 'right':
            # 次の区間の左端より右には行けない
            upper = self._audio_duration
            if seg_index < len(self._regions) - 1:
                upper = self._regions[seg_index + 1].lines[0].value() - 0.001
            val = min(upper, right_val)
            val = max(val, left_val + min_width)
            val = self._snap(val)
            region.lines[1].setValue(val)

    def _on_line_dropped(self, seg_index, side):
        """ドロップ時: 位置を確定し、テーブルに通知する"""
        if self._editing_locked:
            return

        # 現在の全区間を読み取る
        new_segments = []
        for region in self._regions:
            s = self._snap(region.lines[0].value())
            e = self._snap(region.lines[1].value())
            new_segments.append((s, e))

        self._segments = new_segments
        self.segments_changed.emit(new_segments)
