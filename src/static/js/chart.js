/**
 * chart.js - ECharts 热脉冲双联图渲染模块
 *   Grid 0 (Top):    3路实时温度曲线 (℃) + 当前通道加热脉冲红色 markArea + 现场照片叠加
 *   Grid 1 (Bottom): 当前通道衰减比 (%) [固件 vs 离线重演] + 有液/空管阈值线 + 有液区底色
 */

let chartInstance = null;
let photoEventHandlers = {
    onHover: null,
    onOut: null,
    onClick: null
};

const PHOTO_SERIES_NAME = '现场照片';
const MAX_PHOTO_SNAP_DIFF_MS = 180 * 1000;

export function initChart(domId, handlers = {}) {
    const dom = document.getElementById(domId);
    if (!dom || typeof echarts === 'undefined') return null;
    chartInstance = echarts.init(dom, 'dark');
    photoEventHandlers = {
        onHover: handlers.onPhotoHover || null,
        onOut: handlers.onPhotoOut || null,
        onClick: handlers.onPhotoClick || null
    };

    chartInstance.on('mouseover', (params) => {
        if (params && params.seriesName === PHOTO_SERIES_NAME && photoEventHandlers.onHover) {
            photoEventHandlers.onHover(params);
        }
    });
    chartInstance.on('mouseout', (params) => {
        if (params && params.seriesName === PHOTO_SERIES_NAME && photoEventHandlers.onOut) {
            photoEventHandlers.onOut();
        }
    });
    chartInstance.on('globalout', () => {
        if (photoEventHandlers.onOut) photoEventHandlers.onOut();
    });
    chartInstance.on('click', (params) => {
        if (params && params.seriesName === PHOTO_SERIES_NAME && photoEventHandlers.onClick) {
            photoEventHandlers.onClick(params);
        }
    });

    window.addEventListener('resize', () => {
        if (chartInstance) chartInstance.resize();
    });
    return chartInstance;
}

export function getChartInstance() {
    return chartInstance;
}

function parseTimestampMs(ts) {
    if (!ts) return NaN;
    return new Date(String(ts).replace(' ', 'T')).getTime();
}

function findNearestIndex(tsMsList, targetMs) {
    let lo = 0;
    let hi = tsMsList.length - 1;
    while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (tsMsList[mid] < targetMs) lo = mid + 1;
        else hi = mid;
    }
    if (lo > 0 && Math.abs(tsMsList[lo - 1] - targetMs) <= Math.abs(tsMsList[lo] - targetMs)) {
        return lo - 1;
    }
    return lo;
}

function findValidTempAt(idx, curTemps, data) {
    const primary = curTemps[idx];
    if (primary !== null && primary !== undefined && !Number.isNaN(primary)) {
        return primary;
    }
    for (let offset = 1; offset <= 15; offset++) {
        if (idx - offset >= 0 && curTemps[idx - offset] !== null && curTemps[idx - offset] !== undefined) {
            return curTemps[idx - offset];
        }
        if (idx + offset < curTemps.length && curTemps[idx + offset] !== null && curTemps[idx + offset] !== undefined) {
            return curTemps[idx + offset];
        }
    }
    for (let ch = 1; ch <= 3; ch++) {
        const arr = (data[`ch${ch}`] && data[`ch${ch}`].temp) || [];
        if (arr[idx] !== null && arr[idx] !== undefined) return arr[idx];
    }
    return null;
}

function buildPhotoScatterPoints(timestamps, photos, curTemps, data) {
    if (!timestamps || timestamps.length === 0 || !photos || photos.length === 0) {
        return [];
    }
    const tsMsList = timestamps.map(parseTimestampMs);
    const points = [];

    for (const p of photos) {
        const pMs = parseTimestampMs(p.timestamp);
        if (Number.isNaN(pMs)) continue;
        const nearestIdx = findNearestIndex(tsMsList, pMs);
        const diffMs = Math.abs(tsMsList[nearestIdx] - pMs);
        if (diffMs > MAX_PHOTO_SNAP_DIFF_MS) continue;

        const yVal = findValidTempAt(nearestIdx, curTemps, data);
        if (yVal === null) continue;

        points.push({
            name: p.timestamp,
            value: [timestamps[nearestIdx], yVal],
            symbol: `image://${p.url}`,
            symbolSize: [44, 32],
            symbolOffset: [0, -20],
            photoUrl: p.url,
            photoTimestamp: p.timestamp
        });
    }
    return points;
}

function computeRatioAxisBounds(value, rEmpPct, rLiqPct) {
    const hasData = value && Number.isFinite(value.min) && Number.isFinite(value.max);
    const low = hasData ? Math.min(value.min, rEmpPct, rLiqPct) : Math.min(rEmpPct, rLiqPct);
    const high = hasData ? Math.max(value.max, rEmpPct, rLiqPct) : Math.max(rEmpPct, rLiqPct);
    const pad = Math.max(3, (high - low) * 0.12);
    return {
        min: Math.max(0, Math.floor(low - pad)),
        max: Math.min(100, Math.ceil(high + pad))
    };
}

function buildIntervals(timestamps, flagArr, matchVal) {
    const areas = [];
    let startIdx = -1;
    for (let i = 0; i < flagArr.length; i++) {
        if (flagArr[i] === matchVal) {
            if (startIdx < 0) startIdx = i;
        } else if (startIdx >= 0) {
            areas.push([{ xAxis: timestamps[startIdx] }, { xAxis: timestamps[i] }]);
            startIdx = -1;
        }
    }
    if (startIdx >= 0 && timestamps.length > 0) {
        areas.push([{ xAxis: timestamps[startIdx] }, { xAxis: timestamps[timestamps.length - 1] }]);
    }
    return areas;
}

export function renderThermalChart(data, activeChannel, params, photoOptions = {}) {
    if (!chartInstance || !data) return;

    const ts = data.timestamps || [];
    const chKey = `ch${activeChannel}`;
    const cur = data[chKey] || { temp: [], heat: [], fw_ratio: [], fw_state: [], sim_ratio: [], sim_state: [] };

    const heatAreas = buildIntervals(ts, cur.heat || [], 1);
    const liquidAreas = buildIntervals(ts, cur.sim_state || [], 1);

    const rLiqPct = Math.round((params.ratio_liquid || 0.52) * 100);
    const rEmpPct = Math.round((params.ratio_empty || 0.46) * 100);

    const showPhotos = photoOptions.showPhotos !== false;
    const photos = photoOptions.photos || [];
    const photoPoints = showPhotos ? buildPhotoScatterPoints(ts, photos, cur.temp || [], data) : [];

    let zoomStart = 0;
    let zoomEnd = 100;
    if (photoOptions.preserveZoom) {
        const prevOpt = chartInstance.getOption();
        if (prevOpt && prevOpt.dataZoom && prevOpt.dataZoom.length > 0) {
            const dz = prevOpt.dataZoom[0];
            if (typeof dz.start === 'number') zoomStart = dz.start;
            if (typeof dz.end === 'number') zoomEnd = dz.end;
        }
    }

    const legendData = ['CH1 温度', 'CH2 温度', 'CH3 温度', '固件衰减比', '重演衰减比'];
    if (showPhotos && photoPoints.length > 0) {
        legendData.push(PHOTO_SERIES_NAME);
    }

    const seriesList = [
        {
            name: 'CH1 温度',
            type: 'line',
            xAxisIndex: 0,
            yAxisIndex: 0,
            showSymbol: false,
            lineStyle: { width: activeChannel === 1 ? 2.4 : 1.2, color: '#38bdf8' },
            data: (data.ch1 && data.ch1.temp) || [],
            markArea: activeChannel === 1 ? { silent: true, itemStyle: { color: 'rgba(239, 68, 68, 0.18)' }, data: heatAreas } : undefined
        },
        {
            name: 'CH2 温度',
            type: 'line',
            xAxisIndex: 0,
            yAxisIndex: 0,
            showSymbol: false,
            lineStyle: { width: activeChannel === 2 ? 2.4 : 1.2, color: '#4ade80' },
            data: (data.ch2 && data.ch2.temp) || [],
            markArea: activeChannel === 2 ? { silent: true, itemStyle: { color: 'rgba(239, 68, 68, 0.18)' }, data: heatAreas } : undefined
        },
        {
            name: 'CH3 温度',
            type: 'line',
            xAxisIndex: 0,
            yAxisIndex: 0,
            showSymbol: false,
            lineStyle: { width: activeChannel === 3 ? 2.4 : 1.2, color: '#fb923c' },
            data: (data.ch3 && data.ch3.temp) || [],
            markArea: activeChannel === 3 ? { silent: true, itemStyle: { color: 'rgba(239, 68, 68, 0.18)' }, data: heatAreas } : undefined
        },
        {
            name: '固件衰减比',
            type: 'line',
            step: 'end',
            xAxisIndex: 1,
            yAxisIndex: 1,
            showSymbol: false,
            lineStyle: { width: 2, color: '#facc15' },
            data: cur.fw_ratio || [],
            markArea: { silent: true, itemStyle: { color: 'rgba(34, 197, 94, 0.16)' }, data: liquidAreas },
            markLine: {
                silent: true,
                symbol: 'none',
                data: [
                    { yAxis: rLiqPct, lineStyle: { color: '#22c55e', type: 'dashed' }, label: { position: 'insideEndTop', color: '#4ade80', formatter: `有液>${rLiqPct}%` } },
                    { yAxis: rEmpPct, lineStyle: { color: '#94a3b8', type: 'dashed' }, label: { position: 'insideEndBottom', color: '#cbd5e1', formatter: `空管<${rEmpPct}%` } }
                ]
            }
        },
        {
            name: '重演衰减比',
            type: 'line',
            step: 'end',
            xAxisIndex: 1,
            yAxisIndex: 1,
            showSymbol: false,
            lineStyle: { width: 2, type: 'dashed', color: '#c084fc' },
            data: cur.sim_ratio || []
        }
    ];

    if (showPhotos && photoPoints.length > 0) {
        seriesList.push({
            name: PHOTO_SERIES_NAME,
            type: 'scatter',
            xAxisIndex: 0,
            yAxisIndex: 0,
            z: 10,
            cursor: 'pointer',
            itemStyle: {
                shadowBlur: 10,
                shadowColor: 'rgba(56, 189, 248, 0.65)'
            },
            emphasis: {
                scale: 1.25
            },
            tooltip: { show: false },
            data: photoPoints
        });
    }

    const option = {
        backgroundColor: 'transparent',
        animation: false,
        tooltip: {
            trigger: 'axis',
            axisPointer: { type: 'cross', link: [{ xAxisIndex: 'all' }] }
        },
        axisPointer: { link: [{ xAxisIndex: 'all' }] },
        legend: {
            top: 4,
            textStyle: { color: '#cbd5e1', fontSize: 11 },
            data: legendData
        },
        grid: [
            { left: 56, right: 24, top: 38, height: '49%' },
            { left: 56, right: 24, top: '60%', height: '30%' }
        ],
        xAxis: [
            { type: 'category', gridIndex: 0, data: ts, axisLabel: { show: false }, boundaryGap: false },
            { type: 'category', gridIndex: 1, data: ts, boundaryGap: false, axisLabel: { color: '#94a3b8', fontSize: 10 } }
        ],
        yAxis: [
            { type: 'value', gridIndex: 0, name: '温度(℃)', scale: true, splitLine: { lineStyle: { color: '#1e293b' } } },
            {
                type: 'value',
                gridIndex: 1,
                name: '衰减比(%)',
                scale: true,
                min: (val) => computeRatioAxisBounds(val, rEmpPct, rLiqPct).min,
                max: (val) => computeRatioAxisBounds(val, rEmpPct, rLiqPct).max,
                splitLine: { lineStyle: { color: '#1e293b' } }
            }
        ],
        dataZoom: [
            { type: 'inside', xAxisIndex: [0, 1], start: zoomStart, end: zoomEnd },
            { type: 'slider', xAxisIndex: [0, 1], bottom: 2, height: 18, start: zoomStart, end: zoomEnd }
        ],
        series: seriesList
    };

    chartInstance.setOption(option, true);
}
