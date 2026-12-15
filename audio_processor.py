"""
音声処理の中核部分。
読み込み・変換・RMS計算・無音検出・区間抽出・保存を担当。
"""

import subprocess
import tempfile
import os
import re
import wave

import numpy as np
import librosa

# ─── 固定値 ───
FRAME_LENGTH = 1024
HOP_LENGTH = 512
SR = 16000
TIME_PER_FRAME = HOP_LENGTH / SR  # ≒ 0.032秒（32ms）


class AudioProcessor:
    """音声ファイルを読み込み、分析し、分割して保存する"""

    def __init__(self):
        self.audio_data = None   # 音声の波形データ（numpy配列）
        self.sr = SR
        self.rms = None          # 各フレームの音量値
        self.segments = []       # [(開始秒, 終了秒), ...]
        self.threshold = 0.0     # 無音判定の基準値
        self.noise_floor = 0.0   # ノイズの床（下位20%平均）

    # ─── ffmpegの存在確認 ───
    @staticmethod
    def check_ffmpeg():
        """ffmpegが使えるかどうか確認する。使えればTrue"""
        try:
            result = subprocess.run(
                ['ffmpeg', '-version'],
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW
            )
            return result.returncode == 0
        except FileNotFoundError:
            return False

    # ─── ファイル変換 ───
    def convert_to_wav(self, input_path, progress_cb=None):
        """どんな形式でも16kHz・モノラル・wavに変換する"""
        if progress_cb:
            progress_cb(10, "ファイルを変換中...")

        temp_fd, temp_path = tempfile.mkstemp(suffix='.wav')
        os.close(temp_fd)

        cmd = [
            'ffmpeg', '-y', '-i', input_path,
            '-ar', str(SR),
            '-ac', '1',
            '-f', 'wav',
            temp_path
        ]

        result = subprocess.run(
            cmd, capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        if result.returncode != 0:
            if os.path.exists(temp_path):
                os.unlink(temp_path)
            raise RuntimeError(
                "ffmpegでの変換に失敗しました:\n"
                + result.stderr.decode(errors='replace')
            )

        return temp_path

    # ─── 音声読み込み ───
    def load_audio(self, file_path, progress_cb=None):
        """音声ファイルを読み込む（内部でwav変換する）"""
        wav_path = self.convert_to_wav(file_path, progress_cb)

        if progress_cb:
            progress_cb(25, "音声データを読み込み中...")

        try:
            self.audio_data, _ = librosa.load(wav_path, sr=SR, mono=True)
        finally:
            if os.path.exists(wav_path):
                os.unlink(wav_path)

        if progress_cb:
            progress_cb(35, "音声を読み込みました")

    # ─── RMS計算 ───
    def compute_rms(self, progress_cb=None):
        """各フレームの音量（RMS）を計算する"""
        if self.audio_data is None:
            raise RuntimeError("音声が読み込まれていません")

        if progress_cb:
            progress_cb(40, "音量を分析中...")

        self.rms = librosa.feature.rms(
            y=self.audio_data,
            frame_length=FRAME_LENGTH,
            hop_length=HOP_LENGTH
        )[0]

        if progress_cb:
            progress_cb(50, "音量分析完了")

    # ─── 閾値算出 ───
    def compute_threshold(self, multiplier=1.5):
        """
        下位20%の平均を「ノイズの床」とし、
        それに倍率をかけて閾値にする。
        """
        if self.rms is None:
            raise RuntimeError("RMSが計算されていません")

        sorted_rms = np.sort(self.rms)
        bottom_count = max(1, int(len(sorted_rms) * 0.2))
        self.noise_floor = float(np.mean(sorted_rms[:bottom_count]))
        self.threshold = self.noise_floor * multiplier
        return self.threshold

    # ─── 区間検出 ───
    def detect_segments(self, min_silence_ms=80, min_segment_ms=100,
                        padding_ms=10, progress_cb=None):
        """
        無音区間を先に見つける → その隙間が有音区間。
        考え方を逆にすることで検出精度を上げる。
        """
        if self.rms is None or self.threshold <= 0:
            raise RuntimeError("RMSまたは閾値が未設定です")

        if progress_cb:
            progress_cb(60, "区間を検出中...")

        # ① 各フレームが無音かどうか判定
        is_silent = self.rms < self.threshold

        # ② 無音が連続する区間を見つける（最低80ms以上）
        min_silence_frames = max(
            1, int(min_silence_ms / 1000.0 * SR / HOP_LENGTH)
        )

        silence_regions = []
        in_silence = False
        silence_start = 0

        for i in range(len(is_silent)):
            if is_silent[i] and not in_silence:
                silence_start = i
                in_silence = True
            elif not is_silent[i] and in_silence:
                if (i - silence_start) >= min_silence_frames:
                    silence_regions.append((silence_start, i))
                in_silence = False

        # 末尾が無音のまま終わった場合
        if in_silence:
            if (len(is_silent) - silence_start) >= min_silence_frames:
                silence_regions.append((silence_start, len(is_silent)))

        # ③ 無音の隙間 ＝ 有音区間
        total_frames = len(self.rms)
        segments_frames = []

        if not silence_regions:
            # 無音が見つからない → 全体が1つの区間
            segments_frames.append((0, total_frames))
        else:
            # 最初の無音より前
            if silence_regions[0][0] > 0:
                segments_frames.append((0, silence_regions[0][0]))

            # 無音と無音の間
            for i in range(len(silence_regions) - 1):
                seg_start = silence_regions[i][1]
                seg_end = silence_regions[i + 1][0]
                if seg_start < seg_end:
                    segments_frames.append((seg_start, seg_end))

            # 最後の無音より後
            if silence_regions[-1][1] < total_frames:
                segments_frames.append((silence_regions[-1][1], total_frames))

        # ④ 秒数に変換、パディング追加、短い区間を除外
        min_seg_sec = min_segment_ms / 1000.0
        pad_sec = padding_ms / 1000.0
        audio_duration = len(self.audio_data) / SR

        self.segments = []
        for sf, ef in segments_frames:
            start = max(0.0, sf * TIME_PER_FRAME - pad_sec)
            end = min(audio_duration, ef * TIME_PER_FRAME + pad_sec)
            if (end - start) >= min_seg_sec:
                self.segments.append((start, end))

        if progress_cb:
            progress_cb(80, f"{len(self.segments)}個の区間を検出")

        return self.segments

    # ─── 区間の音声データ取得（フェード付き） ───
    def get_segment_audio(self, start_sec, end_sec, fade_ms=5):
        """指定区間の音声をフェード付きで取り出す"""
        s = max(0, int(start_sec * SR))
        e = min(len(self.audio_data), int(end_sec * SR))
        segment = self.audio_data[s:e].copy()

        fade_n = int(fade_ms / 1000.0 * SR)
        if len(segment) > fade_n * 2 and fade_n > 0:
            segment[:fade_n] *= np.linspace(0, 1, fade_n)
            segment[-fade_n:] *= np.linspace(1, 0, fade_n)

        return segment

    # ─── ファイル名の安全化 ───
    @staticmethod
    def sanitize_filename(name):
        """使えない文字を除去し、前後の空白を取り除く"""
        name = name.strip()
        name = re.sub(r'[/\\:*?"<>|]', '', name)
        return name

    @staticmethod
    def resolve_duplicates(names):
        """同じ名前には _1, _2 と番号を付ける"""
        seen = {}
        result = []
        for name in names:
            if name in seen:
                seen[name] += 1
                result.append(f"{name}_{seen[name]}")
            else:
                seen[name] = 0
                result.append(name)
        return result

    # ─── 保存 ───
    def save_segments(self, segments_info, output_dir, progress_cb=None):
        """
        各区間をwavファイルとして保存する。
        segments_info: [(開始秒, 終了秒, 名前), ...]
        戻り値: 名前が空だった行番号のリスト（空なら成功）
        """
        names = []
        errors = []
        for i, (_, _, name) in enumerate(segments_info):
            sanitized = self.sanitize_filename(name)
            if not sanitized:
                errors.append(i)
            names.append(sanitized)

        if errors:
            return errors

        names = self.resolve_duplicates(names)
        os.makedirs(output_dir, exist_ok=True)

        total = len(segments_info)
        for i, ((start, end, _), name) in enumerate(zip(segments_info, names)):
            if progress_cb:
                pct = int(80 + (i / max(1, total)) * 20)
                progress_cb(pct, f"保存中: {name}.wav")

            seg = self.get_segment_audio(start, end, fade_ms=0)
            seg_int16 = (seg * 32767).astype(np.int16)

            filepath = os.path.join(output_dir, f"{name}.wav")

            with wave.open(filepath, 'w') as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(SR)
                wf.writeframes(seg_int16.tobytes())

        if progress_cb:
            progress_cb(100, "保存完了")

        return []

    # ─── フレーム変換ユーティリティ ───
    @staticmethod
    def sec_to_frame(sec):
        """秒 → フレーム番号"""
        return int(sec * SR / HOP_LENGTH)

    @staticmethod
    def frame_to_sec(frame):
        """フレーム番号 → 秒"""
        return frame * TIME_PER_FRAME

    @staticmethod
    def snap_to_frame(sec):
        """秒をフレーム境界にスナップする"""
        frame = round(sec * SR / HOP_LENGTH)
        return frame * TIME_PER_FRAME
