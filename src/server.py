import os
import sys
import csv
import json
import time
import uuid
import asyncio
from datetime import datetime
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, Query
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.middleware.cors import CORSMiddleware
import paho.mqtt.client as mqtt

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sensor_logic import ThermalReplaySimulator, PROBE_PRESETS

SRC_DIR       = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR      = os.path.dirname(SRC_DIR)
DATA_DIR      = os.path.join(ROOT_DIR, "data")
PHOTOS_DIR    = os.path.join(DATA_DIR, "photos")
TEMPLATES_DIR = os.path.join(SRC_DIR, "templates")
STATIC_DIR    = os.path.join(SRC_DIR, "static")

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(PHOTOS_DIR, exist_ok=True)
os.makedirs(TEMPLATES_DIR, exist_ok=True)
os.makedirs(STATIC_DIR, exist_ok=True)

MQTT_BROKER           = "voicevon.vicp.io"
MQTT_PORT             = 1883
MQTT_USERNAME         = "von"
MQTT_PASSWORD         = "von123456"
CAMERA_TRIGGER_TOPIC  = "water/photo/take"
CONFIG_FILE           = os.path.join(DATA_DIR, "config.json")
AUTO_CAPTURE_INTERVAL = 10 * 60

_app_config = {
    "station_name": "dongzhan",
    "sample_interval": 1,
    "auto_capture": False,
    "last_capture_ts": "",
}
_auto_capture_task = None


def _load_config():
    global _app_config
    try:
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                _app_config = {**_app_config, **json.load(f)}
    except Exception as e:
        print(f"[Config] 读取配置失败: {e}")


def _save_config():
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(_app_config, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[Config] 保存配置失败: {e}")


def _publish_sensor_start(station_name: str, interval: int = 1):
    client_id = f"water_start_pub_{uuid.uuid4().hex[:8]}"
    try:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, clean_session=True)
    except AttributeError:
        client = mqtt.Client(client_id=client_id, clean_session=True)
    client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    client.connect(MQTT_BROKER, MQTT_PORT, keepalive=30)
    client.loop_start()
    payload = json.dumps({"name": station_name, "interval": interval})
    info = client.publish("water/sensor/start", payload, qos=2)
    deadline = time.time() + 3
    while not info.is_published() and time.time() < deadline:
        time.sleep(0.05)
    published = info.is_published()
    client.loop_stop()
    client.disconnect()
    if not published:
        raise TimeoutError("MQTT 发布确认超时")
    return payload


def _publish_mqtt_trigger(motion_flag: str = "off"):
    client_id = f"water_capture_req_{uuid.uuid4().hex[:8]}"
    try:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, clean_session=True)
    except AttributeError:
        client = mqtt.Client(client_id=client_id, clean_session=True)
    client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    client.connect(MQTT_BROKER, MQTT_PORT, keepalive=30)
    client.loop_start()
    payload = json.dumps({
        "site_name": _app_config.get("station_name", "dongzhan"),
        "action": "capture",
        "motion": motion_flag,
    })
    info = client.publish(CAMERA_TRIGGER_TOPIC, payload, qos=0)
    deadline = time.time() + 3
    while not info.is_published() and time.time() < deadline:
        time.sleep(0.05)
    published = info.is_published()
    client.loop_stop()
    client.disconnect()
    if not published:
        raise TimeoutError("MQTT 发布确认超时")


async def _auto_capture_loop():
    while True:
        try:
            await asyncio.to_thread(_publish_mqtt_trigger)
            _app_config["last_capture_ts"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            _save_config()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[AutoCapture] 定时拍摄触发失败: {e}")
        await asyncio.sleep(AUTO_CAPTURE_INTERVAL)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _auto_capture_task
    _load_config()
    if _app_config.get("auto_capture"):
        _auto_capture_task = asyncio.create_task(_auto_capture_loop())
    yield
    if _auto_capture_task and not _auto_capture_task.done():
        _auto_capture_task.cancel()


app = FastAPI(title="Water Thermal Logger Analysis Server", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^https?://.*$",
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

templates = Jinja2Templates(directory=TEMPLATES_DIR)
app.mount("/photos", StaticFiles(directory=PHOTOS_DIR), name="photos")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def _parse_float(val: str):
    val = (val or "").strip()
    if not val:
        return None
    try:
        return float(val)
    except ValueError:
        return None


def _parse_int(val: str, default: int = 0) -> int:
    val = (val or "").strip()
    if not val:
        return default
    try:
        return int(float(val))
    except ValueError:
        return default


def _parse_thermal_row(row: list):
    if len(row) < 21:
        return None
    ts_str = row[0].strip()
    try:
        ts_dt = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None

    channels = []
    for i in range(3):
        base = 3 + i * 6
        channels.append({
            "temp":  _parse_float(row[base]),
            "heat":  _parse_int(row[base + 1], 0) != 0,
            "ratio": _parse_float(row[base + 2]),
            "state": _parse_int(row[base + 3], 2),
            "probe": _parse_int(row[base + 4], 0),
            "dt":    _parse_float(row[base + 5]),
        })

    return {
        "ts_str":    ts_str,
        "ts_dt":     ts_dt,
        "bus_v5":    _parse_float(row[1]),
        "active_ch": _parse_int(row[2], 0),
        "channels":  channels,
    }


def _create_simulators(cool_skip, cool_mid, cool_end, ratio_liquid, ratio_empty):
    return [
        ThermalReplaySimulator(
            channel_id=i + 1,
            cool_skip=cool_skip,
            cool_mid=cool_mid,
            cool_end=cool_end,
            ratio_liquid=ratio_liquid,
            ratio_empty=ratio_empty,
        )
        for i in range(3)
    ]


@app.get("/", response_class=HTMLResponse)
async def read_index(request: Request):
    return templates.TemplateResponse(request, "index.html")


@app.get("/api/presets")
async def get_presets():
    return PROBE_PRESETS


@app.get("/api/available_dates")
async def get_available_dates():
    dates = []
    if os.path.exists(DATA_DIR):
        for fname in os.listdir(DATA_DIR):
            if fname.startswith("thermal_") and fname.endswith(".csv"):
                d_str = fname[8:16]
                if len(d_str) == 8 and d_str.isdigit():
                    dates.append(f"{d_str[:4]}-{d_str[4:6]}-{d_str[6:8]}")
    dates.sort(reverse=True)
    return dates


@app.get("/api/photos")
async def get_photos(date: str = Query(..., description="YYYY-MM-DD")):
    date_compact = date.replace("-", "")
    date_dir = os.path.join(PHOTOS_DIR, date_compact)
    photos = []
    if os.path.isdir(date_dir):
        for fname in sorted(os.listdir(date_dir)):
            if not fname.lower().endswith((".jpg", ".jpeg", ".png", ".gif")):
                continue
            parts = os.path.splitext(fname)[0].split("_")
            if len(parts) >= 3 and len(parts[1]) == 8 and len(parts[2]) >= 6:
                d_part, t_part = parts[1], parts[2][:6]
                ts_str = f"{d_part[:4]}-{d_part[4:6]}-{d_part[6:8]} {t_part[:2]}:{t_part[2:4]}:{t_part[4:6]}"
            else:
                ts_str = f"{date} 00:00:00"
            photos.append({
                "timestamp": ts_str,
                "filename": fname,
                "url": f"/photos/{date_compact}/{fname}",
            })
    return photos


@app.post("/api/capture")
async def trigger_capture(motion: str = Query("off")):
    motion_val = "on" if str(motion).lower() in ("on", "true", "1") else "off"
    try:
        await asyncio.to_thread(_publish_mqtt_trigger, motion_val)
        _app_config["last_capture_ts"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _save_config()
        return {"ok": True, "timestamp": _app_config["last_capture_ts"], "motion": motion_val}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/api/auto_capture")
async def get_auto_capture():
    return {
        "auto_capture": bool(_app_config.get("auto_capture", False)),
        "interval_sec": AUTO_CAPTURE_INTERVAL,
        "last_capture_ts": _app_config.get("last_capture_ts", ""),
    }


@app.post("/api/auto_capture")
async def set_auto_capture(enabled: str = Query(...)):
    global _auto_capture_task
    flag = enabled.lower() in ("on", "true", "1")
    _app_config["auto_capture"] = flag
    _save_config()
    if flag:
        if _auto_capture_task is None or _auto_capture_task.done():
            _auto_capture_task = asyncio.create_task(_auto_capture_loop())
    else:
        if _auto_capture_task and not _auto_capture_task.done():
            _auto_capture_task.cancel()
            _auto_capture_task = None
    return await get_auto_capture()


@app.get("/api/station_config")
async def get_station_config():
    return {
        "station_name": _app_config.get("station_name", "dongzhan"),
        "sample_interval": int(_app_config.get("sample_interval", 1)),
    }


@app.post("/api/station_config")
async def update_station_config(request: Request):
    body = await request.json()
    new_name = str(body.get("station_name", "")).strip()
    new_interval = max(1, int(body.get("sample_interval", 1)))
    if not new_name:
        return {"ok": False, "error": "站点名称不能为空"}
    _app_config["station_name"] = new_name
    _app_config["sample_interval"] = new_interval
    _save_config()
    try:
        await asyncio.to_thread(_publish_sensor_start, new_name, new_interval)
        return {"ok": True, "station_name": new_name, "sample_interval": new_interval}
    except Exception as e:
        return {"ok": True, "station_name": new_name, "sample_interval": new_interval, "warning": str(e)}


@app.get("/api/history")
async def get_history(
    date: str = Query(..., description="YYYY-MM-DD"),
    cool_skip: float = Query(0.0),
    cool_mid: float = Query(10.0),
    cool_end: float = Query(30.0),
    ratio_liquid: float = Query(0.52),
    ratio_empty: float = Query(0.46),
    downsample: int = Query(1, ge=1, le=60),
):
    csv_path = os.path.join(DATA_DIR, f"thermal_{date.replace('-', '')}.csv")
    empty_resp = {
        "date": date,
        "total_points": 0,
        "timestamps": [],
        "bus_v5": [],
        "active_ch": [],
        "ch1": {"temp": [], "heat": [], "fw_ratio": [], "fw_state": [], "sim_ratio": [], "sim_state": [], "probe": 0, "cycles": []},
        "ch2": {"temp": [], "heat": [], "fw_ratio": [], "fw_state": [], "sim_ratio": [], "sim_state": [], "probe": 0, "cycles": []},
        "ch3": {"temp": [], "heat": [], "fw_ratio": [], "fw_state": [], "sim_ratio": [], "sim_state": [], "probe": 0, "cycles": []},
    }
    if not os.path.exists(csv_path):
        return empty_resp

    sims = _create_simulators(cool_skip, cool_mid, cool_end, ratio_liquid, ratio_empty)
    timestamps = []
    bus_v5_list = []
    active_ch_list = []
    ch_out = [
        {"temp": [], "heat": [], "fw_ratio": [], "fw_state": [], "sim_ratio": [], "sim_state": [], "probe": 0, "cycles": []}
        for _ in range(3)
    ]

    total_rows = 0
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.reader(f)
        next(reader, None)  # skip header
        for idx, raw_row in enumerate(reader):
            parsed = _parse_thermal_row(raw_row)
            if not parsed:
                continue
            total_rows += 1
            sim_res = []
            for i in range(3):
                ch_d = parsed["channels"][i]
                ch_out[i]["probe"] = ch_d["probe"]
                sim_res.append(sims[i].process_point(ch_d["temp"], ch_d["heat"], parsed["ts_dt"], parsed["ts_str"]))

            if idx % downsample == 0:
                timestamps.append(parsed["ts_str"])
                bus_v5_list.append(parsed["bus_v5"])
                active_ch_list.append(parsed["active_ch"])
                for i in range(3):
                    ch_d = parsed["channels"][i]
                    ch_out[i]["temp"].append(ch_d["temp"])
                    ch_out[i]["heat"].append(1 if ch_d["heat"] else 0)
                    ch_out[i]["fw_ratio"].append(round(ch_d["ratio"] * 100.0, 2) if ch_d["ratio"] is not None else None)
                    ch_out[i]["fw_state"].append(ch_d["state"])
                    sr = sim_res[i]["sim_ratio"]
                    ch_out[i]["sim_ratio"].append(round(sr * 100.0, 2) if sr is not None else None)
                    ch_out[i]["sim_state"].append(sim_res[i]["sim_state"])

    for i in range(3):
        ch_out[i]["cycles"] = sims[i].cycles

    return {
        "date": date,
        "total_points": total_rows,
        "timestamps": timestamps,
        "bus_v5": bus_v5_list,
        "active_ch": active_ch_list,
        "ch1": ch_out[0],
        "ch2": ch_out[1],
        "ch3": ch_out[2],
    }


@app.get("/api/stream")
async def stream_realtime(
    request: Request,
    cool_skip: float = Query(0.0),
    cool_mid: float = Query(10.0),
    cool_end: float = Query(30.0),
    ratio_liquid: float = Query(0.52),
    ratio_empty: float = Query(0.46),
):
    sims = _create_simulators(cool_skip, cool_mid, cool_end, ratio_liquid, ratio_empty)

    async def event_generator():
        current_date = datetime.now().strftime("%Y%m%d")
        csv_path = os.path.join(DATA_DIR, f"thermal_{current_date}.csv")
        byte_offset = 0

        # 预热当天历史以同步重演器状态并定位文件末尾
        if os.path.exists(csv_path):
            with open(csv_path, "r", encoding="utf-8") as f:
                f.readline()
                for line in f:
                    row = next(csv.reader([line]), [])
                    parsed = _parse_thermal_row(row)
                    if parsed:
                        for i in range(3):
                            ch_d = parsed["channels"][i]
                            sims[i].process_point(ch_d["temp"], ch_d["heat"], parsed["ts_dt"], parsed["ts_str"])
                byte_offset = f.tell()

        yield f"event: ready\ndata: {json.dumps({'date': current_date, 'offset': byte_offset})}\n\n"
        last_hb = time.time()

        while True:
            if await request.is_disconnected():
                break

            today = datetime.now().strftime("%Y%m%d")
            if today != current_date:
                current_date = today
                csv_path = os.path.join(DATA_DIR, f"thermal_{current_date}.csv")
                byte_offset = 0
                for s in sims:
                    s.reset()

            if os.path.exists(csv_path):
                size = os.path.getsize(csv_path)
                if size < byte_offset:
                    byte_offset = 0
                if size > byte_offset:
                    new_points = []
                    with open(csv_path, "r", encoding="utf-8") as f:
                        f.seek(byte_offset)
                        for line in f:
                            if not line.endswith("\n"):
                                break
                            byte_offset = f.tell()
                            row = next(csv.reader([line]), [])
                            parsed = _parse_thermal_row(row)
                            if not parsed:
                                continue
                            pt = {
                                "timestamp": parsed["ts_str"],
                                "bus_v5": parsed["bus_v5"],
                                "active_ch": parsed["active_ch"],
                            }
                            for i in range(3):
                                ch_d = parsed["channels"][i]
                                sr = sims[i].process_point(ch_d["temp"], ch_d["heat"], parsed["ts_dt"], parsed["ts_str"])
                                pt[f"ch{i+1}"] = {
                                    "temp": ch_d["temp"],
                                    "heat": 1 if ch_d["heat"] else 0,
                                    "fw_ratio": round(ch_d["ratio"] * 100.0, 2) if ch_d["ratio"] is not None else None,
                                    "fw_state": ch_d["state"],
                                    "sim_ratio": round(sr["sim_ratio"] * 100.0, 2) if sr["sim_ratio"] is not None else None,
                                    "sim_state": sr["sim_state"],
                                }
                            new_points.append(pt)
                    if new_points:
                        yield f"event: data\ndata: {json.dumps({'points': new_points})}\n\n"

            if time.time() - last_hb >= 15:
                last_hb = time.time()
                yield ": heartbeat\n\n"

            await asyncio.sleep(1.0)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
