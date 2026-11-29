import os
import time
import json
import csv
import base64
from datetime import datetime
import paho.mqtt.client as mqtt

# ==========================================
#  MQTT 采集与持久化配置 (Thermal Pulse v2)
# ==========================================
MQTT_BROKER    = "voicevon.vicp.io"
MQTT_PORT      = 1883
MQTT_USERNAME  = "von"
MQTT_PASSWORD  = "von123456"
MQTT_CLIENT_ID = "water_logger_daemon_pc"
MQTT_TOPIC     = "water/sensor/status"

ROOT_DIR    = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR    = os.path.join(ROOT_DIR, "data")
PHOTOS_DIR  = os.path.join(DATA_DIR, "photos")
CONFIG_FILE = os.path.join(DATA_DIR, "config.json")

CSV_HEADERS = [
    "timestamp", "bus_v5", "active_ch",
    "ch1_t", "ch1_heat", "ch1_ratio", "ch1_state", "ch1_probe", "ch1_dt",
    "ch2_t", "ch2_heat", "ch2_ratio", "ch2_state", "ch2_probe", "ch2_dt",
    "ch3_t", "ch3_heat", "ch3_ratio", "ch3_state", "ch3_probe", "ch3_dt",
]


def load_config():
    cfg = {"station_name": "dongzhan", "sample_interval": 1}
    try:
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
    except Exception as e:
        print(f"[Config] 读取配置失败: {e}")
    return cfg


_init_cfg = load_config()
STATION_NAME    = _init_cfg.get("station_name", "dongzhan")
SAMPLE_INTERVAL = int(_init_cfg.get("sample_interval", 1))

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(PHOTOS_DIR, exist_ok=True)


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code == 0:
        cfg = load_config()
        station = cfg.get("station_name", "dongzhan")
        interval = int(cfg.get("sample_interval", 1))

        print("[MQTT] 成功连接至 MQTT Broker!")
        client.subscribe(MQTT_TOPIC)
        client.subscribe(f"water/photo/status/{station}")
        client.subscribe("water/photo/status/+")

        trigger_payload = json.dumps({"name": station, "interval": interval})
        client.publish("water/sensor/start", trigger_payload, qos=2)
        print(f"[MQTT] 已发送启动指令至 water/sensor/start: {trigger_payload}")
    else:
        print(f"[MQTT] 连接失败，错误码: {reason_code}")


def on_disconnect(client, userdata, *args, **kwargs):
    reason_code = args[1] if len(args) >= 2 else (args[0] if len(args) >= 1 else kwargs.get("reason_code"))
    rc_val = getattr(reason_code, "value", reason_code)
    if rc_val == 0 or str(reason_code) == "Success":
        print("[MQTT] 连接已正常关闭。")
    else:
        print(f"[MQTT] 连接断开 ({reason_code})，准备自动重连...")


def _detect_image_ext(payload: bytes):
    if payload[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if payload[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if payload[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    return None


def _parse_photo_timestamp(data: dict):
    ts_field = data.get("timestamp", data.get("ts"))
    if ts_field is not None:
        try:
            if isinstance(ts_field, (int, float)):
                return datetime.fromtimestamp(ts_field)
            return datetime.strptime(str(ts_field), "%Y-%m-%d %H:%M:%S")
        except Exception:
            pass
    return datetime.now()


def _on_camera_message(msg):
    try:
        payload = msg.payload
        img = None
        ts = datetime.now()
        ext = _detect_image_ext(payload)
        if ext:
            img = payload
        else:
            data = json.loads(payload.decode("utf-8"))
            ts = _parse_photo_timestamp(data)
            for key in ("image", "data", "photo", "jpg", "jpeg", "base64", "frame"):
                val = data.get(key)
                if isinstance(val, str) and val:
                    try:
                        decoded = base64.b64decode(val)
                    except Exception:
                        continue
                    ext = _detect_image_ext(decoded)
                    if ext:
                        img = decoded
                        break
        if not img:
            return
        date_dir = os.path.join(PHOTOS_DIR, ts.strftime("%Y%m%d"))
        os.makedirs(date_dir, exist_ok=True)
        filename = f"photo_{ts.strftime('%Y%m%d_%H%M%S')}{ext}"
        path = os.path.join(date_dir, filename)
        seq = 1
        while os.path.exists(path):
            filename = f"photo_{ts.strftime('%Y%m%d_%H%M%S')}_{seq}{ext}"
            path = os.path.join(date_dir, filename)
            seq += 1
        with open(path, "wb") as f:
            f.write(img)
            f.flush()
            os.fsync(f.fileno())
        print(f"[Photo] {ts.strftime('%Y-%m-%d %H:%M:%S')} 已保存 {filename} ({len(img)}B)")
    except Exception as e:
        print(f"[ERROR] 照片保存异常: {e}")


def format_thermal_csv_row(data: dict, now: datetime | None = None) -> list | None:
    """将 Thermal Pulse v2 JSON 转换为 21 列 CSV 行；协议不符返回 None"""
    if data.get("ver") != 2:
        return None
    channels = data.get("channels")
    if not isinstance(channels, list) or len(channels) < 3:
        return None

    now = now or datetime.now()
    ts_str = now.strftime("%Y-%m-%d %H:%M:%S")
    bus_v5 = data.get("bus_v5", "")
    active_ch = data.get("active_ch", 0)

    row = [ts_str, bus_v5, active_ch]
    for i in range(3):
        ch = channels[i] if isinstance(channels[i], dict) else {}
        t_now = ch.get("t_now")
        heat = 1 if ch.get("heating") else 0
        ratio = ch.get("cool_ratio")
        state = ch.get("state", 2)
        probe = ch.get("probe_type", 0)
        dt_val = ch.get("delta_t", 0.0)
        row.extend([
            "" if t_now is None else f"{float(t_now):.2f}",
            heat,
            "" if ratio is None else f"{float(ratio):.4f}",
            int(state),
            int(probe),
            "" if dt_val is None else f"{float(dt_val):.2f}",
        ])
    return row


def _on_sensor_message(msg):
    try:
        data = json.loads(msg.payload.decode("utf-8"))
        if data.get("ver") != 2:
            return
        cfg = load_config()
        target_station = cfg.get("station_name", STATION_NAME)
        msg_name = data.get("name", "")
        if target_station and msg_name and msg_name != target_station:
            return

        now = datetime.now()
        row = format_thermal_csv_row(data, now)
        if row is None:
            return

        csv_path = os.path.join(DATA_DIR, f"thermal_{now.strftime('%Y%m%d')}.csv")
        with open(csv_path, mode="a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if f.tell() == 0:
                writer.writerow(CSV_HEADERS)
            writer.writerow(row)
            f.flush()
            os.fsync(f.fileno())

        print(
            f"[Thermal] {row[0]} 5V={row[1]}V | "
            f"CH1={row[3]}℃(r={row[5]},s={row[6]}) "
            f"CH2={row[9]}℃(r={row[11]},s={row[12]}) "
            f"CH3={row[15]}℃(r={row[17]},s={row[18]})"
        )
    except json.JSONDecodeError:
        print(f"[ERROR] 非法 JSON 数据包: {msg.payload[:64]}")
    except Exception as e:
        print(f"[ERROR] 数据写入异常: {e}")


def on_message(client, userdata, msg):
    if msg.topic.startswith("water/photo/"):
        _on_camera_message(msg)
    else:
        _on_sensor_message(msg)


def main():
    print("==================================================")
    print("  Water Thermal Logger 采集服务已启动 (Thermal v2)")
    print(f"  站点名称: {STATION_NAME} | 采样间隔: {SAMPLE_INTERVAL}s")
    print(f"  数据目录: {DATA_DIR}")
    print("==================================================")

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=MQTT_CLIENT_ID)
    client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=30)

    while True:
        try:
            print(f"[MQTT] 正在连接至 {MQTT_BROKER}:{MQTT_PORT} ...")
            client.connect(MQTT_BROKER, MQTT_PORT, keepalive=60)
            client.loop_forever()
        except KeyboardInterrupt:
            print("\n[System] 正在退出采集服务...")
            client.disconnect()
            break
        except Exception as e:
            print(f"[ERROR] 连接异常: {e}，5 秒后重试...")
            time.sleep(5)


if __name__ == "__main__":
    main()
