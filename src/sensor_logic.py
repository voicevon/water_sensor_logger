"""
热脉冲液位传感离线算法重演器 (Thermal Pulse v2)
1:1 复刻 ESP32 ThermalChannel.cpp 的峰值追踪 + 冷却衰减比状态机：
  - 不锈钢薄壁管默认: cool_skip=0s,  cool_mid=10s, cool_end=30s, ratio_liquid=0.52, ratio_empty=0.46
  - 陶瓷厚壁管默认:   cool_skip=10s, cool_mid=30s, cool_end=60s, ratio_liquid=0.75, ratio_empty=0.70
"""

from datetime import datetime

STATE_EMPTY = 0
STATE_LIQUID = 1
STATE_WAIT = 2
STATE_FAULT = 3

PEAK_WINDOW_S = 5.0
MIN_DROP_C = 0.30

PROBE_PRESETS = {
    "steel": {
        "cool_skip": 0,
        "cool_mid": 10,
        "cool_end": 30,
        "ratio_liquid": 0.52,
        "ratio_empty": 0.46,
    },
    "ceramic": {
        "cool_skip": 10,
        "cool_mid": 30,
        "cool_end": 60,
        "ratio_liquid": 0.75,
        "ratio_empty": 0.70,
    },
}


class ThermalReplaySimulator:
    """单通道离线热脉冲算法重演器"""

    def __init__(
        self,
        channel_id: int = 1,
        cool_skip: float = 0.0,
        cool_mid: float = 10.0,
        cool_end: float = 30.0,
        ratio_liquid: float = 0.52,
        ratio_empty: float = 0.46,
    ):
        self.channel_id = channel_id
        self.cool_skip = max(0.0, float(cool_skip))
        self.cool_mid = max(self.cool_skip + 1.0, float(cool_mid))
        self.cool_end = max(self.cool_mid + 1.0, float(cool_end))
        self.ratio_liquid = float(ratio_liquid)
        self.ratio_empty = float(ratio_empty)
        self.reset()

    def reset(self):
        self.phase = "IDLE"  # IDLE, HEATING, FIND_PEAK, WAIT_START, WAIT_MID, WAIT_END
        self.prev_heating = False
        self.t0 = None
        self.t_peak = None
        self.peak_ts = None
        self.heat_end_ts = None
        self.t_cool_start = None
        self.t_cool_mid = None
        self.cool_ratio = None
        self.state = STATE_WAIT
        self.cycles = []

    def _finalize(self, t_end: float, ts_str: str):
        self.phase = "IDLE"
        if self.t_cool_start is None or self.t_cool_mid is None:
            return
        drop_mid = self.t_cool_start - self.t_cool_mid
        drop_end = self.t_cool_start - t_end
        if drop_end >= MIN_DROP_C:
            r = max(0.0, min(1.0, drop_mid / drop_end))
            self.cool_ratio = round(r, 4)
            if self.state in (STATE_WAIT, STATE_FAULT):
                self.state = STATE_LIQUID if r > self.ratio_liquid else STATE_EMPTY
            elif r > self.ratio_liquid:
                self.state = STATE_LIQUID
            elif r < self.ratio_empty:
                self.state = STATE_EMPTY

            delta_t = round((self.t_peak - self.t0), 2) if (self.t_peak is not None and self.t0 is not None) else 0.0
            self.cycles.append({
                "timestamp": ts_str,
                "t0": round(self.t0, 2) if self.t0 is not None else None,
                "t_peak": round(self.t_peak, 2) if self.t_peak is not None else None,
                "delta_t": delta_t,
                "drop_mid": round(drop_mid, 2),
                "drop_end": round(drop_end, 2),
                "cool_ratio": self.cool_ratio,
                "state": self.state,
            })

    def process_point(self, temp_c: float | None, heating: bool, ts: datetime, ts_str: str = "") -> dict:
        t_sec = ts.timestamp()
        if temp_c is None:
            self.phase = "IDLE"
            self.prev_heating = False
            self.state = STATE_FAULT
            return {"sim_ratio": self.cool_ratio, "sim_state": self.state}

        if self.state == STATE_FAULT:
            if self.cool_ratio is not None:
                self.state = STATE_LIQUID if self.cool_ratio > self.ratio_liquid else STATE_EMPTY
            else:
                self.state = STATE_WAIT

        # 检测加热脉冲上升沿 / 下降沿
        if heating and not self.prev_heating:
            # 若上一轮冷却窗口接近尾声，先收尾结算
            if self.phase == "WAIT_END" and self.peak_ts is not None:
                min_early = max(self.cool_mid, self.cool_end - 5.0)
                if (t_sec - self.peak_ts) >= min_early:
                    self._finalize(temp_c, ts_str)
            self.t0 = temp_c
            self.t_peak = temp_c
            self.peak_ts = t_sec
            self.phase = "HEATING"
        elif (not heating) and self.prev_heating:
            self.heat_end_ts = t_sec
            if self.t_peak is None or temp_c >= self.t_peak:
                self.t_peak = temp_c
                self.peak_ts = t_sec
            self.phase = "FIND_PEAK"

        self.prev_heating = heating

        if self.phase == "HEATING":
            if self.t_peak is None or temp_c >= self.t_peak:
                self.t_peak = temp_c
                self.peak_ts = t_sec
        elif self.phase == "FIND_PEAK":
            if self.t_peak is None or temp_c >= self.t_peak:
                self.t_peak = temp_c
                self.peak_ts = t_sec
            if self.heat_end_ts is not None and (t_sec - self.heat_end_ts) >= PEAK_WINDOW_S:
                if self.cool_skip <= 0:
                    self.t_cool_start = self.t_peak
                    self.phase = "WAIT_MID"
                else:
                    self.phase = "WAIT_START"
        elif self.phase == "WAIT_START":
            if self.peak_ts is not None and (t_sec - self.peak_ts) >= self.cool_skip:
                self.t_cool_start = temp_c
                self.phase = "WAIT_MID"
        elif self.phase == "WAIT_MID":
            if self.peak_ts is not None and (t_sec - self.peak_ts) >= self.cool_mid:
                self.t_cool_mid = temp_c
                self.phase = "WAIT_END"
        elif self.phase == "WAIT_END":
            if self.peak_ts is not None and (t_sec - self.peak_ts) >= self.cool_end:
                self._finalize(temp_c, ts_str)

        return {"sim_ratio": self.cool_ratio, "sim_state": self.state}
