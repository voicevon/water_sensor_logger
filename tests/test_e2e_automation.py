import os
import sys
import csv
import time
import json
import math
import socket
import urllib.request
import subprocess
from datetime import datetime, timedelta

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT_DIR, "data")
sys.path.insert(0, os.path.join(ROOT_DIR, "src"))

from logger import CSV_HEADERS, format_thermal_csv_row
from sensor_logic import ThermalReplaySimulator, STATE_EMPTY, STATE_LIQUID

PORT = 8000
BASE_URL = f"http://127.0.0.1:{PORT}"

if sys.platform == "win32":
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")


def log(msg, status="INFO"):
    print(f"[{status}] {msg}")


def is_port_in_use(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def http_get(path, timeout=5):
    req = urllib.request.Request(f"{BASE_URL}{path}", headers={"User-Agent": "ThermalAutoTester/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read()


def generate_synthetic_thermal_csv(csv_path: str):
    """生成 1 轮完整的 3 通道热脉冲测试 CSV（CH1 不锈钢空管、CH2 不锈钢有液、CH3 陶瓷有液）"""
    os.makedirs(os.path.dirname(csv_path), exist_ok=True)
    start_dt = datetime(2026, 11, 28, 12, 0, 0)
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(CSV_HEADERS)
        for sec in range(120):
            ts = start_dt + timedelta(seconds=sec)
            # CH1 (不锈钢空管): 0..9s 加热 (+10℃), 之后慢冷 (tau=25s -> frac_10_30 ≈ 0.39 -> EMPTY)
            ch1_h = 1 if sec < 10 else 0
            if sec < 10:
                ch1_t = 25.0 + sec * 1.0
            else:
                ch1_t = 25.0 + 10.0 * math.exp(-(sec - 10) / 25.0)

            # CH2 (不锈钢有液): 0..9s 加热 (+10℃), 之后快冷 (tau=10s -> frac_10_30 ≈ 0.66 -> LIQUID)
            ch2_h = 1 if sec < 10 else 0
            if sec < 10:
                ch2_t = 24.0 + sec * 1.0
            else:
                ch2_t = 24.0 + 10.0 * math.exp(-(sec - 10) / 10.0)

            # CH3 (陶瓷有液): 0..29s 加热 (+12℃), 之后快冷
            ch3_h = 1 if sec < 30 else 0
            if sec < 30:
                ch3_t = 23.0 + sec * 0.4
            else:
                ch3_t = 23.0 + 12.0 * math.exp(-(sec - 30) / 16.0)

            w.writerow([
                ts.strftime("%Y-%m-%d %H:%M:%S"), 5.02, 0,
                f"{ch1_t:.2f}", ch1_h, "0.3900", 0, 0, "10.00",
                f"{ch2_t:.2f}", ch2_h, "0.6600", 1, 0, "10.00",
                f"{ch3_t:.2f}", ch3_h, "0.8200", 1, 1, "12.00",
            ])


def run_all_tests():
    print("=" * 64)
    print("   Water Thermal Logger v2 全量自动化端到端验证套件")
    print("=" * 64)

    total_tests = 0
    passed_tests = 0

    def assert_test(name, condition, extra=""):
        nonlocal total_tests, passed_tests
        total_tests += 1
        if condition:
            passed_tests += 1
            log(f"{name} {extra}", "PASS")
            return True
        log(f"{name} FAILED! {extra}", "FAIL")
        return False

    # 1. 单元测试：format_thermal_csv_row & ThermalReplaySimulator
    sample_mqtt = {
        "ver": 2,
        "name": "dongzhan",
        "bus_v5": 5.04,
        "bus_v5_ok": True,
        "active_ch": 1,
        "calibrating": False,
        "channels": [
            {"ch": 1, "t_now": 25.12, "heating": False, "cool_ratio": 0.40, "state": 0, "probe_type": 0, "delta_t": 9.8},
            {"ch": 2, "t_now": 31.45, "heating": True, "cool_ratio": 0.62, "state": 1, "probe_type": 0, "delta_t": 8.1},
            {"ch": 3, "t_now": None, "heating": False, "cool_ratio": None, "state": 3, "probe_type": 1, "delta_t": 0.0},
        ],
    }
    row = format_thermal_csv_row(sample_mqtt, datetime(2026, 11, 28, 12, 0, 0))
    assert_test("测试 1.1: MQTT v2 -> 21列 CSV 格式化", row is not None and len(row) == 21 and row[3] == "25.12" and row[15] == "")

    # 生成临时测试 CSV
    test_date_compact = "20990101"
    test_date_iso = "2099-01-01"
    temp_csv = os.path.join(DATA_DIR, f"thermal_{test_date_compact}.csv")
    generate_synthetic_thermal_csv(temp_csv)

    # 直接验证离线重演器：CH1 空管 vs CH2 有液
    sim_empty = ThermalReplaySimulator(channel_id=1, cool_skip=0, cool_mid=10, cool_end=30, ratio_liquid=0.52, ratio_empty=0.46)
    sim_liquid = ThermalReplaySimulator(channel_id=2, cool_skip=0, cool_mid=10, cool_end=30, ratio_liquid=0.52, ratio_empty=0.46)
    with open(temp_csv, "r", encoding="utf-8") as f:
        r = csv.reader(f)
        next(r)
        for line in r:
            ts = datetime.strptime(line[0], "%Y-%m-%d %H:%M:%S")
            sim_empty.process_point(float(line[3]), line[4] == "1", ts, line[0])
            sim_liquid.process_point(float(line[9]), line[10] == "1", ts, line[0])
    assert_test("测试 1.2: ThermalReplaySimulator 空管判定", sim_empty.state == STATE_EMPTY, f"ratio={sim_empty.cool_ratio}")
    assert_test("测试 1.3: ThermalReplaySimulator 有液判定", sim_liquid.state == STATE_LIQUID, f"ratio={sim_liquid.cool_ratio}")

    # 2. 启动临时 Web 服务
    server_process = None
    if not is_port_in_use(PORT):
        server_process = subprocess.Popen(
            [sys.executable, os.path.join(ROOT_DIR, "src", "server.py")],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for _ in range(25):
            if is_port_in_use(PORT):
                break
            time.sleep(0.2)

    if not is_port_in_use(PORT):
        log("Web Server 启动失败", "FAIL")
        if os.path.exists(temp_csv):
            os.remove(temp_csv)
        return False

    try:
        st, content = http_get("/")
        html_str = content.decode("utf-8")
        assert_test("测试 2.1: GET / (200 OK)", st == 200)
        assert_test("测试 2.2: 核心热脉冲 DOM 元素存在", 'id="chart"' in html_str and 'id="preset-select"' in html_str and 'id="skip-slider"' in html_str)

        for s_url in ["/static/js/echarts.min.js", "/static/css/style.css", "/static/js/app.js", "/static/js/chart.js", "/static/js/api.js", "/static/js/modal.js"]:
            st, data = http_get(s_url)
            assert_test(f"测试 3: 静态资源 {s_url}", st == 200 and len(data) > 0, f"({len(data):,}B)")

        # JS 严格模式静态检查
        import re
        js_dir = os.path.join(ROOT_DIR, "src", "static", "js")
        for jf in ["app.js", "chart.js", "api.js", "modal.js"]:
            with open(os.path.join(js_dir, jf), "r", encoding="utf-8") as f:
                code = f.read()
            undeclared = []
            for idx, line in enumerate(code.split("\n")):
                m = re.match(r"^\s*([a-zA-Z_$][a-zA-Z0-9_$]*)\s*=[^=]", line)
                if m:
                    vn = m.group(1)
                    if vn not in ["window", "export", "import"] and not re.search(r"\b(let|const|var|function|import)\s+" + re.escape(vn) + r"\b", code):
                        undeclared.append((idx + 1, vn))
            assert_test(f"测试 4: JS 严格模式检查 ({jf})", len(undeclared) == 0, f"未声明变量: {undeclared}")

        st, data = http_get("/api/available_dates")
        dates = json.loads(data.decode("utf-8"))
        assert_test("测试 5: GET /api/available_dates 包含测试日期", st == 200 and test_date_iso in dates)

        st, data = http_get("/api/presets")
        presets = json.loads(data.decode("utf-8"))
        assert_test("测试 6: GET /api/presets", st == 200 and "steel" in presets and "ceramic" in presets)

        st, data = http_get(f"/api/history?date={test_date_iso}&cool_skip=0&cool_mid=10&cool_end=30&ratio_liquid=0.52&ratio_empty=0.46&downsample=1")
        hist = json.loads(data.decode("utf-8"))
        assert_test(
            "测试 7: GET /api/history 热脉冲三通道与重演结果",
            st == 200
            and hist["total_points"] == 120
            and hist["ch1"]["sim_state"][-1] == STATE_EMPTY
            and hist["ch2"]["sim_state"][-1] == STATE_LIQUID
            and len(hist["ch1"]["cycles"]) >= 1,
            f"pts={hist['total_points']}, ch1_cycles={len(hist['ch1']['cycles'])}",
        )

        # SSE 流握手测试
        req = urllib.request.Request(f"{BASE_URL}/api/stream?cool_skip=0&cool_mid=10&cool_end=30")
        with urllib.request.urlopen(req, timeout=5) as resp:
            first_line = resp.readline().decode("utf-8").strip()
            assert_test("测试 8: GET /api/stream SSE 握手", resp.status == 200 and "event: ready" in first_line, first_line)

    finally:
        if server_process:
            server_process.terminate()
            try:
                server_process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                server_process.kill()
        if os.path.exists(temp_csv):
            os.remove(temp_csv)

    print("=" * 64)
    print(f"  自测汇总: {passed_tests}/{total_tests} 通过")
    print("=" * 64)
    return passed_tests == total_tests


if __name__ == "__main__":
    ok = run_all_tests()
    sys.exit(0 if ok else 1)
