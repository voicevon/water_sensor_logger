/**
 * app.js - Water Thermal Logger 主控制入口 (Thermal Pulse v2)
 */
import * as api from './api.js';
import * as chart from './chart.js';
import * as modal from './modal.js';

const PRESETS = {
    steel: { cool_skip: 0, cool_mid: 10, cool_end: 30, ratio_liquid: 52, ratio_empty: 46 },
    ceramic: { cool_skip: 10, cool_mid: 30, cool_end: 60, ratio_liquid: 75, ratio_empty: 70 }
};

const STATE_MAP = {
    0: { text: '空管 (EMPTY)', cls: 'dry' },
    1: { text: '有液 (LIQUID)', cls: 'wet' },
    2: { text: '等待 (WAIT)', cls: 'dry' },
    3: { text: '故障 (FAULT)', cls: 'wet' }
};

let currentChannel = 1;
let currentData = null;
let liveMode = false;
let liveEventSource = null;
let liveAddedCount = 0;

function getThermalParams() {
    return {
        cool_skip: Number(document.getElementById('skip-slider')?.value || 0),
        cool_mid: Number(document.getElementById('mid-slider')?.value || 10),
        cool_end: Number(document.getElementById('end-slider')?.value || 30),
        ratio_liquid: Number(document.getElementById('rliq-slider')?.value || 52) / 100.0,
        ratio_empty: Number(document.getElementById('remp-slider')?.value || 46) / 100.0,
        downsample: Number(document.getElementById('downsample-select')?.value || 1)
    };
}

function updateParamLabels() {
    const skipEl = document.getElementById('skip-val');
    const midEl = document.getElementById('mid-val');
    const endEl = document.getElementById('end-val');
    const rliqEl = document.getElementById('rliq-val');
    const rempEl = document.getElementById('remp-val');
    if (skipEl) skipEl.textContent = `${document.getElementById('skip-slider').value} 秒`;
    if (midEl) midEl.textContent = `${document.getElementById('mid-slider').value} 秒`;
    if (endEl) endEl.textContent = `${document.getElementById('end-slider').value} 秒`;
    if (rliqEl) rliqEl.textContent = `${document.getElementById('rliq-slider').value}%`;
    if (rempEl) rempEl.textContent = `${document.getElementById('remp-slider').value}%`;
}

function updateMetrics() {
    if (!currentData) return;
    const ch = currentData[`ch${currentChannel}`];
    if (!ch) return;

    const validTemps = (ch.temp || []).filter(v => v !== null && v !== undefined);
    const tempEl = document.getElementById('metric-temp-range');
    if (tempEl) {
        tempEl.textContent = validTemps.length > 0
            ? `${Math.min(...validTemps).toFixed(2)} ~ ${Math.max(...validTemps).toFixed(2)} ℃`
            : '--';
    }

    const lastFwR = [...(ch.fw_ratio || [])].reverse().find(v => v !== null && v !== undefined);
    const lastSimR = [...(ch.sim_ratio || [])].reverse().find(v => v !== null && v !== undefined);
    const ratioEl = document.getElementById('metric-ratio-latest');
    if (ratioEl) {
        const fwStr = lastFwR !== undefined ? `${Number(lastFwR).toFixed(1)}%` : '--';
        const simStr = lastSimR !== undefined ? `${Number(lastSimR).toFixed(1)}%` : '--';
        ratioEl.textContent = `${fwStr} / ${simStr}`;
    }

    const ptsEl = document.getElementById('metric-points-count');
    if (ptsEl) {
        const cyc = (ch.cycles || []).length;
        ptsEl.textContent = `${cyc} 周期 / ${currentData.total_points || 0} 秒`;
    }

    const lastFwS = (ch.fw_state || []).length ? ch.fw_state[ch.fw_state.length - 1] : 2;
    const lastSimS = (ch.sim_state || []).length ? ch.sim_state[ch.sim_state.length - 1] : 2;
    const stTag = document.getElementById('current-state-tag');
    if (stTag) {
        const info = STATE_MAP[lastFwS] || STATE_MAP[2];
        const simInfo = STATE_MAP[lastSimS] || STATE_MAP[2];
        stTag.className = `state-tag ${info.cls}`;
        stTag.textContent = `固件:${info.text} | 重演:${simInfo.text}`;
    }
}

function setStatus(text, isLive = false) {
    const t = document.getElementById('status-text');
    const dot = document.getElementById('status-dot');
    if (t) t.textContent = text;
    if (dot) dot.style.background = isLive ? '#22c55e' : '#38bdf8';
}

async function fetchData() {
    const dateSelect = document.getElementById('date-select');
    const selectedDate = dateSelect?.value || api.todayLocal();
    const params = getThermalParams();
    setStatus('计算中...');
    try {
        const data = await api.fetchHistoryData({ date: selectedDate, ...params });
        currentData = data;
        chart.renderThermalChart(currentData, currentChannel, params);
        updateMetrics();
        const photos = await api.fetchPhotos(selectedDate);
        renderPhotoStrip(photos);
        setStatus(`已加载 ${data.total_points || 0} 秒`, liveMode);
    } catch (err) {
        console.error('加载热脉冲历史数据失败:', err);
        setStatus('加载失败');
    }
}

function renderPhotoStrip(photos) {
    const card = document.getElementById('photo-card');
    const strip = document.getElementById('photo-strip');
    const count = document.getElementById('photo-count');
    if (!card || !strip) return;
    if (!photos || photos.length === 0) {
        card.style.display = 'none';
        return;
    }
    card.style.display = 'block';
    if (count) count.textContent = `共 ${photos.length} 张`;
    strip.innerHTML = photos.map(p => (
        `<div class="photo-item" onclick="openPhotoModal('${p.url}','${p.timestamp}')">` +
        `<img src="${p.url}" loading="lazy" alt="${p.filename}">` +
        `<div class="photo-time">${p.timestamp.slice(11)}</div></div>`
    )).join('');
}

function stopLiveStream() {
    if (liveEventSource) {
        liveEventSource.close();
        liveEventSource = null;
    }
    liveMode = false;
    const badge = document.getElementById('live-badge');
    if (badge) badge.classList.remove('active');
}

function startLiveStream() {
    stopLiveStream();
    liveMode = true;
    liveAddedCount = 0;
    const params = getThermalParams();
    liveEventSource = api.createEventSourceStream(params);
    const badge = document.getElementById('live-badge');
    if (badge) badge.classList.add('active');

    liveEventSource.addEventListener('data', (ev) => {
        try {
            const payload = JSON.parse(ev.data);
            const pts = payload.points || [];
            if (!currentData || pts.length === 0) return;
            for (const pt of pts) {
                currentData.timestamps.push(pt.timestamp);
                currentData.bus_v5.push(pt.bus_v5);
                currentData.active_ch.push(pt.active_ch);
                currentData.total_points = (currentData.total_points || 0) + 1;
                for (let i = 1; i <= 3; i++) {
                    const src = pt[`ch${i}`];
                    const dst = currentData[`ch${i}`];
                    if (src && dst) {
                        dst.temp.push(src.temp);
                        dst.heat.push(src.heat);
                        dst.fw_ratio.push(src.fw_ratio);
                        dst.fw_state.push(src.fw_state);
                        dst.sim_ratio.push(src.sim_ratio);
                        dst.sim_state.push(src.sim_state);
                    }
                }
            }
            liveAddedCount += pts.length;
            const txt = document.getElementById('live-count-text');
            if (txt) txt.textContent = `LIVE · +${liveAddedCount} pts`;
            chart.renderThermalChart(currentData, currentChannel, getThermalParams());
            updateMetrics();
        } catch (e) {
            console.error('SSE 解析失败:', e);
        }
    });
}

window.switchChannel = (ch) => {
    currentChannel = ch;
    document.querySelectorAll('.channel-tabs .tab-btn').forEach((btn, idx) => {
        btn.classList.toggle('active', idx + 1 === ch);
    });
    if (currentData) {
        chart.renderThermalChart(currentData, currentChannel, getThermalParams());
        updateMetrics();
    }
};

window.applyPreset = (key) => {
    const p = PRESETS[key];
    if (!p) return;
    document.getElementById('skip-slider').value = p.cool_skip;
    document.getElementById('mid-slider').value = p.cool_mid;
    document.getElementById('end-slider').value = p.cool_end;
    document.getElementById('rliq-slider').value = p.ratio_liquid;
    document.getElementById('remp-slider').value = p.ratio_empty;
    updateParamLabels();
    fetchData();
};

window.onThermalParamInput = () => {
    const presetSel = document.getElementById('preset-select');
    if (presetSel) presetSel.value = 'custom';
    updateParamLabels();
};

window.fetchData = fetchData;
window.openSettingsModal = modal.openSettingsModal;
window.closeSettingsModal = modal.closeSettingsModal;
window.onBackdropClick = modal.onBackdropClick;
window.switchSettingsTab = modal.switchSettingsTab;

window.openPhotoModal = (url, ts) => {
    const m = document.getElementById('photo-modal');
    const img = document.getElementById('photo-modal-img');
    const t = document.getElementById('photo-modal-time');
    if (m && img && t) {
        img.src = url;
        t.textContent = ts;
        m.classList.add('open');
    }
};
window.closePhotoModal = () => {
    const m = document.getElementById('photo-modal');
    if (m) m.classList.remove('open');
};

window.saveStationConfig = async () => {
    const input = document.getElementById('station-name-input');
    if (!input) return;
    const res = await api.saveStationConfig(input.value.trim());
    if (res && res.ok) {
        const tag = document.getElementById('current-station-name');
        if (tag) tag.textContent = res.station_name;
    }
};

window.triggerCapture = async () => {
    try {
        await api.requestImmediateCapture();
    } catch (e) {
        console.error('拍照失败:', e);
    }
};

window.toggleAutoCapture = async () => {
    const cb = document.getElementById('auto-capture-checkbox');
    if (!cb) return;
    await api.setAutoCaptureState(cb.checked);
};

window.toggleLiveMode = () => {
    const cb = document.getElementById('live-checkbox');
    if (!cb) return;
    if (cb.checked) startLiveStream();
    else stopLiveStream();
};

window.setShowChartPhotos = () => {};

document.addEventListener('DOMContentLoaded', async () => {
    chart.initChart('chart');
    updateParamLabels();
    const cfg = await api.fetchStationConfig();
    if (cfg && cfg.station_name) {
        const tag = document.getElementById('current-station-name');
        const inp = document.getElementById('station-name-input');
        if (tag) tag.textContent = cfg.station_name;
        if (inp) inp.value = cfg.station_name;
    }
    const ac = await api.loadAutoCaptureState();
    const acCb = document.getElementById('auto-capture-checkbox');
    if (acCb) acCb.checked = !!ac.auto_capture;
    await api.fetchDates();
    await fetchData();
});
