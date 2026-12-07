document.addEventListener('DOMContentLoaded', function () {
    'use strict';

    const form = document.getElementById('analysis-form');
    if (!form) return;

    const byId = id => document.getElementById(id);
    const start = byId('start_date');
    const end = byId('end_date');
    const granularity = byId('granularity');
    const dimension = byId('type');
    const trendMode = byId('analysis-trend-mode');
    const submit = byId('analysis-submit');
    const results = byId('analysis-results');
    const chartArea = byId('analysis-charts');
    const empty = byId('analysis-empty');
    const status = byId('analysis-status');
    const errorBox = byId('analysis-error');
    const presets = [...form.querySelectorAll('[data-days]')];
    const number = new Intl.NumberFormat('zh-CN');
    const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 });
    const palette = ['#256e61', '#437ca4', '#be8240', '#8465a5', '#609650', '#c26370', '#487e8b', '#9a784f'];
    const grainLabels = { day: '按天', week: '按周', month: '按月' };
    const charts = new Map();
    let activeRequest;
    let dashboard;

    function presetStart(days) {
        const date = new Date(form.dataset.today + 'T00:00:00Z');
        date.setUTCDate(date.getUTCDate() - days + 1);
        return date.toISOString().slice(0, 10);
    }

    function syncPresets() {
        presets.forEach(button => {
            const active = end.value === form.dataset.today && start.value === presetStart(Number(button.dataset.days));
            button.setAttribute('aria-pressed', String(active));
        });
    }

    for (const button of presets) {
        button.addEventListener('click', () => {
            const days = Number(button.dataset.days);
            start.value = presetStart(days);
            end.value = form.dataset.today;
            granularity.value = days <= 30 ? 'day' : days <= 90 ? 'week' : 'month';
            load();
        });
    }
    start.addEventListener('input', syncPresets);
    end.addEventListener('input', syncPresets);
    form.addEventListener('submit', event => {
        event.preventDefault();
        load();
    });
    dimension.addEventListener('change', () => {
        if (dashboard && dashboard.summary.total) renderDetail(dashboard);
    });
    trendMode.addEventListener('change', () => {
        if (dashboard && dashboard.summary.total) renderTrend(dashboard);
    });

    function setBusy(busy) {
        results.setAttribute('aria-busy', String(busy));
        submit.disabled = busy;
    }

    function showError(message) {
        results.hidden = true;
        status.textContent = '';
        errorBox.textContent = message;
        errorBox.hidden = false;
    }

    function updateStats(data) {
        const summary = data.summary;
        for (const [id, value] of Object.entries({
            'stat-total': summary.total,
            'stat-strains': summary.strain_count,
            'stat-locations': summary.location_count,
            'stat-periods': summary.active_periods,
            'stat-missing-strain': summary.missing_strain,
            'stat-missing-location': summary.missing_location,
        })) {
            byId(id).textContent = number.format(value);
        }
    }

    function destroyCharts() {
        charts.forEach(chart => chart.destroy());
        charts.clear();
    }

    function plot(id, type, labels, datasets, options = {}) {
        charts.get(id)?.destroy();
        charts.delete(id);
        const { plugins = {}, ...settings } = options;
        const chart = new Chart(byId(id), {
            type,
            data: { labels, datasets },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: false,
                color: '#405a55',
                font: { family: "'Segoe UI', 'Microsoft YaHei', sans-serif" },
                ...settings,
                plugins: {
                    legend: { display: false },
                    tooltip: { displayColors: false },
                    ...plugins,
                },
            },
        });
        charts.set(id, chart);
    }

    function categoryColors(categories) {
        let named = 0;
        return categories.map(item => item.kind === 'missing' ? '#a7b1af'
            : item.kind === 'other' ? '#6b7d95' : palette[named++ % palette.length]);
    }

    function distinguishCategories(items) {
        const names = new Set(items.filter(item => item.kind === 'named').map(item => item.label));
        return items.map(item => {
            if (item.kind === 'named' || !names.has(item.label)) return item;
            let label = item.label + '（系统分组）';
            while (names.has(label)) label += '·';
            return { ...item, label };
        });
    }

    function countAxis({ stacked = false, title = '记录数' } = {}) {
        return {
            beginAtZero: true, stacked,
            title: { display: true, text: title },
            ticks: { precision: 0, maxTicksLimit: 5 },
            grid: { color: '#e5ece6' },
            border: { display: false },
        };
    }

    function timeAxis(stacked = false) {
        return {
            stacked,
            ticks: { autoSkip: true, maxTicksLimit: 8, maxRotation: 0 },
            grid: { display: false },
            border: { color: '#dfe7e1' },
        };
    }

    function shorten(label, max) {
        const chars = [...label];
        return chars.length > max ? chars.slice(0, max - 1).join('') + '…' : label;
    }

    function setTable(id, rows) {
        const body = byId(id);
        const fragment = document.createDocumentFragment();
        for (const values of rows) {
            const row = document.createElement('tr');
            for (const value of values) {
                const cell = document.createElement('td');
                cell.textContent = value;
                row.append(cell);
            }
            fragment.append(row);
        }
        body.replaceChildren(fragment);
    }

    function drawLegend(items, colors, total) {
        const legend = byId('strain-legend');
        legend.replaceChildren(...items.map((item, index) => {
            const entry = document.createElement('li');
            const swatch = document.createElement('span');
            swatch.className = 'analysis-swatch';
            swatch.style.backgroundColor = colors[index];
            swatch.setAttribute('aria-hidden', 'true');
            const label = document.createElement('span');
            label.textContent = item.label;
            const value = document.createElement('strong');
            value.textContent = percent.format(item.count / total);
            entry.append(swatch, label, value);
            return entry;
        }));
    }

    function renderDetail(data) {
        const items = distinguishCategories(data.series[dimension.value] || data.series.strain);
        const colors = categoryColors(items);
        plot('detail-chart', 'bar', data.labels, items.map((item, index) => ({
            label: item.label,
            data: item.data,
            backgroundColor: colors[index],
            maxBarThickness: 32,
        })), {
            interaction: { mode: 'index', intersect: false },
            scales: { x: timeAxis(true), y: countAxis({ stacked: true }) },
            plugins: {
                legend: {
                    display: true, position: 'bottom',
                    labels: {
                        usePointStyle: true, boxWidth: 8,
                        generateLabels(chart) {
                            return Chart.defaults.plugins.legend.labels.generateLabels(chart).map(item => ({
                                ...item, text: shorten(item.text, 15),
                            }));
                        },
                    },
                },
                tooltip: {
                    displayColors: true,
                    filter: context => context.raw > 0,
                    callbacks: {
                        footer: entries => entries.length ? '已显示 ' + number.format(entries.reduce(
                            (sum, entry) => sum + entry.raw, 0
                        )) + ' 条' : '',
                    },
                },
            },
        });
        const rows = [];
        data.labels.forEach((period, index) => {
            items.forEach(item => {
                if (item.data[index] > 0) rows.push([period, item.label, number.format(item.data[index])]);
            });
        });
        setTable('detail-rows', rows);
    }

    function renderTrend({ labels, totals }) {
        let runningTotal = 0;
        const cumulative = totals.map(count => (runningTotal += count));
        const showCumulative = trendMode.value === 'cumulative';
        const title = showCumulative ? '累计记录数' : '记录数';
        plot('trend-chart', 'line', labels, [{
            label: title,
            data: showCumulative ? cumulative : totals,
            borderColor: palette[0],
            backgroundColor: 'rgba(37,110,97,0.13)',
            borderWidth: 2.5,
            fill: 'origin',
            cubicInterpolationMode: 'monotone',
            pointRadius: labels.length <= 31 ? 3 : 0,
            pointHoverRadius: 5,
        }], {
            interaction: { mode: 'index', intersect: false },
            scales: { x: timeAxis(), y: countAxis({ title }) },
        });
        setTable('trend-rows', labels.map((label, index) => [
            label, number.format(totals[index]), number.format(cumulative[index]),
        ]));
    }

    function renderCharts(data) {
        const { summary } = data;
        const strains = distinguishCategories(data.strains);
        const locations = distinguishCategories(data.locations);
        renderTrend(data);
        const strainColors = categoryColors(strains);
        plot('strain-chart', 'doughnut', strains.map(item => item.label), [{
            data: strains.map(item => item.count),
            backgroundColor: strainColors,
            borderColor: '#fff',
            borderWidth: 2,
        }], {
            cutout: '67%',
            plugins: { tooltip: { callbacks: {
                label: context => context.label + '：' + number.format(context.raw) + ' 条（' +
                    percent.format(context.raw / summary.total) + '）',
            } } },
        });
        drawLegend(strains, strainColors, summary.total);

        plot('location-chart', 'bar', locations.map(item => item.label), [{
            label: '样品记录',
            data: locations.map(item => item.count),
            backgroundColor: categoryColors(locations),
            maxBarThickness: 22,
            borderRadius: 4,
        }], {
            indexAxis: 'y',
            scales: {
                x: countAxis(),
                y: {
                    grid: { display: false },
                    border: { display: false },
                    ticks: {
                        autoSkip: false,
                        callback(value) {
                            return shorten(this.getLabelForValue(value), this.chart.width < 390 ? 11 : 18);
                        },
                    },
                },
            },
            plugins: { tooltip: { callbacks: {
                label: context => number.format(context.raw) + ' 条（' + percent.format(context.raw / summary.total) + '）',
            } } },
        });
        const countRows = items => items.map(item => [
            item.label, number.format(item.count), percent.format(item.count / summary.total),
        ]);
        setTable('strain-rows', countRows(strains));
        setTable('location-rows', countRows(locations));
        renderDetail(data);
    }

    async function load() {
        activeRequest?.abort();
        activeRequest = null;
        dashboard = null;
        destroyCharts();
        results.hidden = true;
        errorBox.hidden = true;
        syncPresets();

        if (!start.value || !end.value || start.value > end.value) {
            setBusy(false);
            showError(start.value && end.value ? '开始日期不能晚于结束日期。' : '请选择开始日期和结束日期。');
            return;
        }
        if (typeof Chart !== 'function') {
            setBusy(false);
            showError('图表组件加载失败，请刷新页面后重试。');
            return;
        }
        const controller = new AbortController();
        activeRequest = controller;
        let timedOut = false;
        const timeout = setTimeout(() => {
            timedOut = true;
            controller.abort();
        }, 20000);
        setBusy(true);
        status.textContent = '正在加载趋势数据…';

        const params = new URLSearchParams(new FormData(form));
        const url = new URL(form.action, window.location.href);
        url.search = params.toString();
        let message = '暂时无法加载趋势数据，请重试。';
        try {
            const response = await fetch(url, { signal: controller.signal });
            const data = await response.json();
            if (!response.ok) {
                if (typeof data.error === 'string') message = data.error;
                throw new Error(message);
            }
            if (activeRequest !== controller) return;
            if (!Array.isArray(data.labels) || !Array.isArray(data.totals) ||
                !Array.isArray(data.strains) || !Array.isArray(data.locations) ||
                !data.summary || !data.series) {
                throw new Error('Unexpected dashboard response');
            }
            byId('analysis-range').textContent = params.get('start_date') + ' 至 ' + params.get('end_date') +
                ' · ' + grainLabels[params.get('granularity')];
            updateStats(data);
            const hasData = data.summary.total > 0;
            empty.hidden = hasData;
            chartArea.hidden = !hasData;
            results.hidden = false;
            if (hasData) renderCharts(data);
            dashboard = data;
            status.textContent = '统计已更新，共 ' + number.format(data.summary.total) + ' 条样品记录。';
        } catch {
            if (activeRequest !== controller) return;
            destroyCharts();
            showError(timedOut ? '查询超时，请缩短日期范围后重试。' : message);
        } finally {
            clearTimeout(timeout);
            if (activeRequest === controller) {
                activeRequest = null;
                setBusy(false);
            }
        }
    }

    load();
});
