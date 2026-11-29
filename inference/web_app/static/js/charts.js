/**
 * charts.js - Chart.js integrations for Executive Financial & Audit Dashboard
 * Adheres to Apple Design System colors, rounded corners, and smooth transitions.
 */

document.addEventListener('DOMContentLoaded', () => {
    initDashboardCharts();
});

function initDashboardCharts() {
    const rawDataElement = document.getElementById('dashboard-metrics-data');
    if (!rawDataElement) return;

    let metricsData;
    try {
        metricsData = JSON.parse(rawDataElement.textContent);
    } catch (e) {
        console.error('Failed to parse dashboard metrics JSON:', e);
        return;
    }

    renderMonthlyTrendChart(metricsData.monthly_trend || []);
    renderCategoryDonutChart(metricsData.expense_categories || []);
    renderAuditDonutChart(metricsData.audit_stats || {});
    renderVendorBarChart(metricsData.top_vendors || []);
}

function formatCurrencyShort(num) {
    if (num >= 1e9) return (num / 1e9).toFixed(1) + ' tỷ';
    if (num >= 1e6) return (num / 1e6).toFixed(1) + ' tr';
    if (num >= 1e3) return (num / 1e3).toFixed(0) + ' k';
    return num.toLocaleString('vi-VN');
}

function renderMonthlyTrendChart(trendData) {
    const ctx = document.getElementById('chart-monthly-trend');
    if (!ctx) return;

    const labels = trendData.map(d => d.month);
    const totals = trendData.map(d => d.total_amount);
    const counts = trendData.map(d => d.doc_count);

    new Chart(ctx, {
        type: 'bar',
        data: {
            labels: labels.length ? labels : ['Chưa có dữ liệu'],
            datasets: [
                {
                    label: 'Tổng chi phí (VND)',
                    data: totals.length ? totals : [0],
                    backgroundColor: 'rgba(13, 148, 136, 0.78)',
                    hoverBackgroundColor: 'rgba(15, 118, 110, 0.95)',
                    borderRadius: 8,
                    yAxisID: 'y'
                },
                {
                    label: 'Số lượng hóa đơn',
                    data: counts.length ? counts : [0],
                    type: 'line',
                    borderColor: 'rgba(5, 150, 105, 0.9)',
                    backgroundColor: 'rgba(5, 150, 105, 0.12)',
                    pointBackgroundColor: '#059669',
                    pointRadius: 4,
                    fill: false,
                    tension: 0.35,
                    yAxisID: 'y1'
                }
            ]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: 'index', intersect: false },
            plugins: {
                legend: { position: 'top', labels: { boxWidth: 12, font: { family: 'SF Pro Text, -apple-system, sans-serif' } } },
                tooltip: {
                    callbacks: {
                        label: function(context) {
                            if (context.datasetIndex === 0) {
                                return 'Chi phí: ' + Number(context.raw).toLocaleString('vi-VN') + ' đ';
                            }
                            return 'Số hóa đơn: ' + context.raw;
                        }
                    }
                }
            },
            scales: {
                y: {
                    type: 'linear',
                    display: true,
                    position: 'left',
                    grid: { color: 'rgba(0,0,0,0.04)' },
                    ticks: {
                        callback: function(value) { return formatCurrencyShort(value); },
                        font: { family: 'SF Mono, monospace', size: 11 }
                    }
                },
                y1: {
                    type: 'linear',
                    display: true,
                    position: 'right',
                    grid: { drawOnChartArea: false },
                    ticks: {
                        stepSize: 1,
                        font: { family: 'SF Mono, monospace', size: 11 }
                    }
                },
                x: {
                    grid: { display: false }
                }
            }
        }
    });
}

function renderCategoryDonutChart(categories) {
    const ctx = document.getElementById('chart-category-donut');
    if (!ctx) return;

    const labels = categories.map(c => c.category);
    const data = categories.map(c => c.total_amount);
    const colors = [
        'rgba(13, 148, 136, 0.88)',
        'rgba(5, 150, 105, 0.85)',
        'rgba(217, 119, 6, 0.85)',
        'rgba(15, 118, 110, 0.85)',
        'rgba(140, 132, 124, 0.75)'
    ];

    new Chart(ctx, {
        type: 'doughnut',
        data: {
            labels: labels.length ? labels : ['Chưa phân loại'],
            datasets: [{
                data: data.length ? data : [1],
                backgroundColor: colors.slice(0, labels.length || 1),
                borderWidth: 2,
                borderColor: '#ffffff'
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { position: 'bottom', labels: { boxWidth: 10, padding: 12 } },
                tooltip: {
                    callbacks: {
                        label: function(context) {
                            const val = context.raw;
                            return ' ' + context.label + ': ' + Number(val).toLocaleString('vi-VN') + ' đ';
                        }
                    }
                }
            },
            cutout: '68%'
        }
    });
}

function renderAuditDonutChart(auditStats) {
    const ctx = document.getElementById('chart-audit-donut');
    if (!ctx) return;

    const pass = auditStats.pass_count || 0;
    const warn = auditStats.warn_count || 0;
    const fail = auditStats.fail_count || 0;
    const total = pass + warn + fail;

    new Chart(ctx, {
        type: 'doughnut',
        data: {
            labels: ['Đạt chuẩn', 'Cần lưu ý', 'Cần sửa'],
            datasets: [{
                data: total > 0 ? [pass, warn, fail] : [1, 0, 0],
                backgroundColor: [
                    'rgba(5, 150, 105, 0.88)',
                    'rgba(217, 119, 6, 0.85)',
                    'rgba(220, 38, 38, 0.85)'
                ],
                borderWidth: 2,
                borderColor: '#ffffff'
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { position: 'bottom', labels: { boxWidth: 10, padding: 12 } },
                tooltip: {
                    callbacks: {
                        label: function(context) {
                            return ' ' + context.label + ': ' + context.raw + ' quy tắc';
                        }
                    }
                }
            },
            cutout: '68%'
        }
    });
}

function renderVendorBarChart(vendors) {
    const ctx = document.getElementById('chart-top-vendors');
    if (!ctx) return;

    const top5 = vendors.slice(0, 5);
    const labels = top5.map(v => v.vendor_name.length > 20 ? v.vendor_name.substring(0, 20) + '...' : v.vendor_name);
    const data = top5.map(v => v.total_amount);

    new Chart(ctx, {
        type: 'bar',
        data: {
            labels: labels.length ? labels : ['Chưa có đối tác'],
            datasets: [{
                label: 'Tổng tiền chi',
                data: data.length ? data : [0],
                backgroundColor: 'rgba(13, 148, 136, 0.82)',
                borderRadius: 6
            }]
        },
        options: {
            indexAxis: 'y',
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { display: false },
                tooltip: {
                    callbacks: {
                        label: function(context) {
                            return ' Chi tiêu: ' + Number(context.raw).toLocaleString('vi-VN') + ' đ';
                        }
                    }
                }
            },
            scales: {
                x: {
                    grid: { color: 'rgba(0,0,0,0.04)' },
                    ticks: {
                        callback: function(val) { return formatCurrencyShort(val); },
                        font: { family: 'SF Mono, monospace', size: 10 }
                    }
                },
                y: {
                    grid: { display: false }
                }
            }
        }
    });
}
