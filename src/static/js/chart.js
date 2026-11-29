/**
 * chart.js - ECharts 热脉冲三联图渲染模块
 *   Grid 0 (Top 48%):    3路实时温度曲线 (℃) + 当前通道加热脉冲红色 markArea
 *   Grid 1 (Middle 28%): 当前通道衰减比 (%) [固件 vs 离线重演] + 有液/空管阈值线 + 有液区底色
 *   Grid 2 (Bottom 14%): 5V 加热母线电压曲线 (V)
 */

let chartInstance = null;

export function initChart(domId) {
    const dom = document.getElementById(domId);
    if (!dom || typeof echarts === 'undefined') return null;
    chartInstance = echarts.init(dom, 'dark');
    window.addEventListener('resize', () => {
        if (chartInstance) chartInstance.resize();
    });
    return chartInstance;
}

export function getChartInstance() {
    return chartInstance;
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

export function renderThermalChart(data, activeChannel, params) {
    if (!chartInstance || !data) return;

    const ts = data.timestamps || [];
    const chKey = `ch${activeChannel}`;
    const cur = data[chKey] || { temp: [], heat: [], fw_ratio: [], fw_state: [], sim_ratio: [], sim_state: [] };

    const heatAreas = buildIntervals(ts, cur.heat || [], 1);
    const liquidAreas = buildIntervals(ts, cur.sim_state || [], 1);

    const rLiqPct = Math.round((params.ratio_liquid || 0.52) * 100);
    const rEmpPct = Math.round((params.ratio_empty || 0.46) * 100);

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
            data: ['CH1 温度', 'CH2 温度', 'CH3 温度', '固件衰减比', '重演衰减比', '5V母线']
        },
        grid: [
            { left: 56, right: 24, top: 38, height: '42%' },
            { left: 56, right: 24, top: '53%', height: '24%' },
            { left: 56, right: 24, top: '81%', height: '11%' }
        ],
        xAxis: [
            { type: 'category', gridIndex: 0, data: ts, axisLabel: { show: false }, boundaryGap: false },
            { type: 'category', gridIndex: 1, data: ts, axisLabel: { show: false }, boundaryGap: false },
            { type: 'category', gridIndex: 2, data: ts, boundaryGap: false, axisLabel: { color: '#94a3b8', fontSize: 10 } }
        ],
        yAxis: [
            { type: 'value', gridIndex: 0, name: '温度(℃)', scale: true, splitLine: { lineStyle: { color: '#1e293b' } } },
            { type: 'value', gridIndex: 1, name: '衰减比(%)', min: 0, max: 100, splitLine: { lineStyle: { color: '#1e293b' } } },
            { type: 'value', gridIndex: 2, name: '5V', min: 4.0, max: 5.6, splitNumber: 2, splitLine: { lineStyle: { color: '#1e293b' } } }
        ],
        dataZoom: [
            { type: 'inside', xAxisIndex: [0, 1, 2] },
            { type: 'slider', xAxisIndex: [0, 1, 2], bottom: 2, height: 18 }
        ],
        series: [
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
                        { yAxis: rLiqPct, lineStyle: { color: '#22c55e', type: 'dashed' }, label: { formatter: `有液>${rLiqPct}%` } },
                        { yAxis: rEmpPct, lineStyle: { color: '#94a3b8', type: 'dashed' }, label: { formatter: `空管<${rEmpPct}%` } }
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
            },
            {
                name: '5V母线',
                type: 'line',
                xAxisIndex: 2,
                yAxisIndex: 2,
                showSymbol: false,
                lineStyle: { width: 1.5, color: '#a78bfa' },
                data: data.bus_v5 || []
            }
        ]
    };

    chartInstance.setOption(option, true);
}
