let latestDetectionSummary = '';
let latestSelectedStrainName = '';
let latestOrbCandidates = [];
let latestMaldiFile = null; // 与当前质谱匹配结果对应的原始文件
let latestMaldiChartBase64 = '';
let latestMaldiCandidates = [];
let latestDetectionImageUrl = '';
let latestSelectedStrainConfidence = null; // 当前所选候选菌种的相对匹配度(0~1)
let latest16sMatchInfo = null; // 16S 匹配成功后的第一名候选，null=未匹配
let latest16sCandidates = [];
let latest16sQuerySequence = ''; // 与当前16S匹配结果对应的实际查询序列
let imageEvidenceRevision = 0;
let maldiEvidenceRevision = 0;
let sequenceEvidenceRevision = 0;
let imageRequestController = null;
let maldiRequestController = null;
let sequenceRequestController = null;
let imageProgressTimers = [];
let validatedImageFile = null;
let previewImageURL = '';
let reportImageURL = '';
let latestReportSnapshot = null;
let reportSavePending = false;
let reportExportPending = false;

function notifyDetectionState() {
    document.dispatchEvent(new CustomEvent('detection:statechange'));
}

function closeDetectionReport() {
    const modal = document.getElementById('report-modal');
    if (modal) modal.style.display = 'none';
    const content = document.getElementById('report-content');
    if (content) content.innerHTML = '';
    latestReportSnapshot = null;
    if (reportImageURL) URL.revokeObjectURL(reportImageURL);
    reportImageURL = '';
}

function currentReportMatches(snapshot) {
    const imageInput = document.getElementById('image-input');
    const maldiInput = document.getElementById('maldi-txt-input');
    return Boolean(snapshot && snapshot === latestReportSnapshot
        && snapshot.image === validatedImageFile
        && imageInput && imageInput.files[0] === snapshot.image
        && (!snapshot.maldiFile || (maldiInput && maldiInput.files[0] === snapshot.maldiFile))
        && snapshot.imageRevision === imageEvidenceRevision
        && snapshot.maldiRevision === maldiEvidenceRevision
        && snapshot.sequenceRevision === sequenceEvidenceRevision);
}

function setReportFieldsBusy(busy) {
    document.querySelectorAll('#report-content input, #report-content textarea').forEach(function(input) {
        input.disabled = busy;
    });
    const closeButton = document.getElementById('close-report-btn');
    if (closeButton) closeButton.disabled = busy;
}

function resetImageEvidence(message) {
    imageEvidenceRevision += 1;
    if (imageRequestController) imageRequestController.abort();
    imageRequestController = null;
    clearDetectProgress(imageProgressTimers);
    imageProgressTimers = [];
    validatedImageFile = null;
    latestOrbCandidates = [];
    latestDetectionSummary = '';
    latestSelectedStrainName = '';
    latestDetectionImageUrl = '';
    latestSelectedStrainConfidence = null;
    const savedEvidenceNote = document.getElementById('saved-evidence-note');
    if (savedEvidenceNote) savedEvidenceNote.hidden = true;
    closeDetectionReport();
    if (previewImageURL) URL.revokeObjectURL(previewImageURL);
    previewImageURL = '';
    const result = document.getElementById('orb-result');
    if (result) {
        result.dataset.state = 'empty';
        result.innerHTML = '<div class="candidate-empty"><span class="candidate-empty-mark">—</span>'
            + '<h3>等待识别结果</h3><p>' + escapeHtml(message || '上传样本图片后，点击「检测」。') + '</p></div>';
    }
    const preview = document.querySelector('.image-preview-card .image-content');
    if (preview) preview.innerHTML = '<div class="empty-state image-empty-state"><h3>等待样本图像</h3><p>请选择清晰、完整的培养皿或菌落图片</p></div>';
    setButtonState(document.getElementById('orb-detect-btn'), false, '检测');
}

function setImageValidationState(state) {
    const input = document.getElementById('image-input');
    const button = document.getElementById('orb-detect-btn');
    if (input) input.dataset.validation = state;
    if (button) button.disabled = state !== 'ready' || button.dataset.loading === 'true';
    notifyDetectionState();
}

document.addEventListener('DOMContentLoaded', function() {
    // 初始化三级下拉框
    initLocationDropdowns();

    // 初始化表单验证
    initFormValidation();

    // 初始化检测按钮
    initDetectionButtons();

    // 初始化MALDI-TOF质谱图上传功能
    initMaldiUpload();

    // 初始化16S RNA匹配功能
    init16sMatching();

    // 初始化报告按钮与弹窗
    initReportActions();

    // 初始化全局事件
    initGlobalEvents();

    // 显示欢迎消息
    showWelcomeMessage();

});

// ===== 三级下拉框功能 =====
function initLocationDropdowns() {
    const classGeneralSelect = document.getElementById('class_general');
    const classLevelOneSelect = document.getElementById('class_levelone');
    const classLevelTwoSelect = document.getElementById('class_leveltwo');
    const fullLocationInput = document.getElementById('full_location');
    const locationContainer = document.querySelector('.location-dropdown-container');

    if (!classGeneralSelect) return;

    // 从后端接口获取分类数据，避免模板内联JS导致编辑器报错
    fetchLocationData(classGeneralSelect, classLevelOneSelect, classLevelTwoSelect, fullLocationInput, null, locationContainer);
}

function populateGeneralDropdown(select, hierarchy) {
    select.innerHTML = '<option value="">请选择大类</option>';
    Object.keys(hierarchy).sort().forEach(general => {
        const option = document.createElement('option');
        option.value = general;
        option.textContent = general;
        select.appendChild(option);
    });
}

function bindDropdownEvents(generalSelect, levelOneSelect, levelTwoSelect, fullLocationInput, hierarchy, locationContainer) {
    // 第0级变化时，更新第一级
    generalSelect.addEventListener('change', function() {
        const selectedGeneral = this.value;

        // 清空并禁用下级下拉框
        levelOneSelect.innerHTML = '<option value="">请选择一级分类</option>';
        levelTwoSelect.innerHTML = '<option value="">请选择二级分类</option>';
        levelOneSelect.disabled = !selectedGeneral;
        levelTwoSelect.disabled = true;
        updateFullLocation(generalSelect, levelOneSelect, levelTwoSelect, fullLocationInput);
        saveLocationMemory(generalSelect, levelOneSelect, levelTwoSelect);

        // 更新容器样式
        updateLocationContainerStyle(locationContainer, generalSelect, levelOneSelect, levelTwoSelect);

        if (selectedGeneral && hierarchy[selectedGeneral]) {
            // 启用第一级下拉框
            levelOneSelect.disabled = false;

            // 填充第一级选项
            Object.keys(hierarchy[selectedGeneral]).sort().forEach(levelOne => {
                const option = document.createElement('option');
                option.value = levelOne;
                option.textContent = levelOne;
                levelOneSelect.appendChild(option);
            });
        }
    });

    // 第一级变化时，更新第二级
    levelOneSelect.addEventListener('change', function() {
        const selectedGeneral = generalSelect.value;
        const selectedLevelOne = this.value;

        // 清空第二级
        levelTwoSelect.innerHTML = '<option value="">请选择二级分类</option>';
        levelTwoSelect.disabled = !selectedLevelOne;
        updateFullLocation(generalSelect, levelOneSelect, levelTwoSelect, fullLocationInput);
        saveLocationMemory(generalSelect, levelOneSelect, levelTwoSelect);

        // 更新容器样式
        updateLocationContainerStyle(locationContainer, generalSelect, levelOneSelect, levelTwoSelect);

        if (selectedGeneral && selectedLevelOne &&
            hierarchy[selectedGeneral] &&
            hierarchy[selectedGeneral][selectedLevelOne]) {

            // 启用第二级下拉框
            levelTwoSelect.disabled = false;

            // 填充第二级选项
            hierarchy[selectedGeneral][selectedLevelOne].sort().forEach(levelTwo => {
                const option = document.createElement('option');
                option.value = levelTwo;
                option.textContent = levelTwo;
                levelTwoSelect.appendChild(option);
            });
        }
    });

    // 第二级变化时，更新完整地址
    levelTwoSelect.addEventListener('change', function() {
        updateFullLocation(generalSelect, levelOneSelect, levelTwoSelect, fullLocationInput);
        saveLocationMemory(generalSelect, levelOneSelect, levelTwoSelect);
        updateLocationContainerStyle(locationContainer, generalSelect, levelOneSelect, levelTwoSelect);
    });

    // 初始样式
    updateLocationContainerStyle(locationContainer, generalSelect, levelOneSelect, levelTwoSelect);
}

function updateLocationContainerStyle(container, generalSelect, levelOneSelect, levelTwoSelect) {
    if (!container) return;

    // 如果所有下拉框都有值，显示成功样式
    if (generalSelect.value && levelOneSelect.value && levelTwoSelect.value) {
        container.style.borderColor = '#28a745';
        container.style.backgroundColor = '#f0fff4';
    } else if (generalSelect.value || levelOneSelect.value) {
        // 如果有部分值，显示警告样式
        container.style.borderColor = '#ffc107';
        container.style.backgroundColor = '#fffbf0';
    } else {
        // 如果没有值，重置样式
        container.style.borderColor = '';
        container.style.backgroundColor = '';
    }
}

function updateFullLocation(generalSelect, levelOneSelect, levelTwoSelect, fullLocationInput) {
    const general = generalSelect.value;
    const levelOne = levelOneSelect.value;
    const levelTwo = levelTwoSelect.value;
    let fullLocation = '';
    if (general && levelOne && levelTwo) {
        fullLocation = `${general}/${levelOne}/${levelTwo}`;
    } else if (general && levelOne) {
        fullLocation = `${general}/${levelOne}`;
    } else if (general) {
        fullLocation = general;
    }

    fullLocationInput.value = fullLocation;
}

// ===== 采样地点：分类未配置时可不填 + 记住上次选择 =====
const LOCATION_MEMORY_KEY = 'hwai_last_location';

function markLocationOptional(generalSelect, levelOneSelect, levelTwoSelect, hierarchy) {
    const empty = !hierarchy || Object.keys(hierarchy).length === 0;
    [generalSelect, levelOneSelect, levelTwoSelect].forEach(sel => {
        if (sel) sel.required = !empty;
    });
    const hint = document.getElementById('location-optional-hint');
    if (hint) hint.style.display = empty ? 'inline' : 'none';
    if (empty) {
        levelOneSelect.disabled = true;
        levelTwoSelect.disabled = true;
    }
}

function saveLocationMemory(generalSelect, levelOneSelect, levelTwoSelect) {
    try {
        localStorage.setItem(LOCATION_MEMORY_KEY, JSON.stringify({
            g: generalSelect.value || '',
            l1: levelOneSelect.value || '',
            l2: levelTwoSelect.value || ''
        }));
    } catch (e) { /* 忽略存储失败 */ }
}

function applyLocationMemory(generalSelect, levelOneSelect, levelTwoSelect, fullLocationInput, hierarchy, locationContainer) {
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem(LOCATION_MEMORY_KEY) || 'null'); } catch (e) { saved = null; }
    if (!saved || !saved.g || !hierarchy || !hierarchy[saved.g]) return;

    generalSelect.value = saved.g;
    generalSelect.dispatchEvent(new Event('change'));
    if (saved.l1 && hierarchy[saved.g] && hierarchy[saved.g][saved.l1]) {
        levelOneSelect.value = saved.l1;
        levelOneSelect.dispatchEvent(new Event('change'));
        if (saved.l2 && Array.isArray(hierarchy[saved.g][saved.l1]) &&
            hierarchy[saved.g][saved.l1].indexOf(saved.l2) >= 0) {
            levelTwoSelect.value = saved.l2;
            levelTwoSelect.dispatchEvent(new Event('change'));
        }
    }
    updateLocationContainerStyle(locationContainer, generalSelect, levelOneSelect, levelTwoSelect);
}

function fetchLocationData(generalSelect, levelOneSelect, levelTwoSelect, fullLocationInput, hierarchy, locationContainer) {
    fetch('/api/location_data')
        .then(response => {
            if (!response.ok) throw new Error('网络响应不正常');
            return response.json();
        })
        .then(data => {
            window.locationHierarchy = data;
            populateGeneralDropdown(generalSelect, data);
            bindDropdownEvents(generalSelect, levelOneSelect, levelTwoSelect, fullLocationInput, data, locationContainer);
            applyLocationMemory(generalSelect, levelOneSelect, levelTwoSelect, fullLocationInput, data, locationContainer);
            markLocationOptional(generalSelect, levelOneSelect, levelTwoSelect, data);
        })
        .catch(error => {
            console.error('获取分类数据失败:', error);
            showDataError();
        });
}

function showDataError() {
    const locationGroup = document.querySelector('.location-group');
    if (!locationGroup) return;

    const errorDiv = document.createElement('div');
    errorDiv.className = 'location-error';
    errorDiv.style.cssText = `
        color: #dc3545;
        font-size: 12px;
        margin-top: 5px;
    `;
    errorDiv.textContent = '加载分类数据失败，请刷新页面重试';
    locationGroup.appendChild(errorDiv);
}

// ===== 表单验证功能 =====
function initFormValidation() {
    const form = document.getElementById('detectionForm');
    if (!form) return;

    // 文件选择反馈 + 即时图片预览
    const fileInput = document.getElementById('image-input');
    if (fileInput) {
        setImageValidationState('empty');
        fileInput.addEventListener('change', function() {
            const replacingImage = Boolean(validatedImageFile || imageRequestController || this.dataset.validation === 'loading');
            resetImageEvidence('样本图片已更新，请重新检测。');
            if (replacingImage) {
                maldiEvidenceRevision += 1;
                sequenceEvidenceRevision += 1;
                if (maldiRequestController) maldiRequestController.abort();
                if (sequenceRequestController) sequenceRequestController.abort();
                maldiRequestController = null;
                sequenceRequestController = null;
                resetMaldiResultArea();
                reset16sResultArea();
                setButtonState(document.getElementById('maldi-generate-btn'), false, '生成质谱图');
                setButtonState(document.getElementById('rna-match-btn'), false, '匹配');
            }
            const revision = imageEvidenceRevision;
            const file = this.files && this.files[0];
            const fileInfo = this.parentNode.querySelector('.file-info');
            if (fileInfo) fileInfo.textContent = '';
            if (!file) {
                setImageValidationState('empty');
                return;
            }
            const reject = function(message) {
                if (revision !== imageEvidenceRevision) return;
                if (previewImageURL) URL.revokeObjectURL(previewImageURL);
                previewImageURL = '';
                fileInput.value = '';
                setImageValidationState('error');
                showError(message);
            };
            if (!/\.(jpe?g|png|bmp|webp)$/i.test(file.name)) {
                reject('请选择 JPG、PNG、BMP 或 WEBP 图片');
                return;
            }
            if (!file.size || file.size >= 20 * 1024 * 1024) {
                reject(file.size ? '图片过大，请选择小于 20 MB 的图片' : '图片内容为空，请重新选择');
                return;
            }
            setImageValidationState('loading');
            previewImageURL = URL.createObjectURL(file);
            const imageURL = previewImageURL;
            const probe = new Image();
            probe.onload = function() {
                if (revision !== imageEvidenceRevision || fileInput.files[0] !== file) return;
                if (!probe.naturalWidth || !probe.naturalHeight || probe.naturalWidth * probe.naturalHeight > 64000000) {
                    reject('图片尺寸无效或过大，请压缩图片后重试');
                    return;
                }
                validatedImageFile = file;
                showFileInfo(fileInput, '已选择: ');
                previewSelectedImage(file, imageURL);
                setImageValidationState('ready');
            };
            probe.onerror = function() { reject('图片无法读取，可能已损坏，请重新选择完整图片'); };
            probe.src = imageURL;
        });
    }
}

// ===== MALDI-TOF质谱图上传功能 =====
function initMaldiUpload() {
    const maldiInput = document.getElementById('maldi-txt-input');
    const maldiBtn = document.getElementById('maldi-generate-btn');

    if (!maldiInput || !maldiBtn) return;

    // 设置MALDI按钮的事件
    maldiBtn.removeEventListener('click', handleMaldiGenerate);
    maldiBtn.addEventListener('click', handleMaldiGenerate);

    // 监听文件选择变化
    maldiInput.addEventListener('change', function(e) {
        maldiEvidenceRevision += 1;
        if (maldiRequestController) maldiRequestController.abort();
        maldiRequestController = null;
        resetMaldiResultArea();
        closeDetectionReport();
        setButtonState(maldiBtn, false, '生成质谱图');
        const file = e.target.files[0];
        if (!file) return;

        const error = maldiUploadError(file, maldiInput);
        if (error) {
            showError(error);
            maldiInput.value = '';
        }

        notifyDetectionState();
    });
}

function maldiUploadError(file, input) {
    if (!file || !/\.txt$/i.test(file.name)) return '请上传 TXT 格式的质谱文件';
    const maxBytes = Number(input.dataset.maxBytes);
    if (!Number.isInteger(maxBytes) || maxBytes <= 0) return '未加载质谱文件大小限制，请刷新页面后重试';
    if (!file.size || file.size > maxBytes) {
        return '请选择非空且不超过 ' + (maxBytes / (1024 * 1024)) + ' MB 的质谱文件';
    }
    return '';
}

function resetMaldiResultArea() {
    latestMaldiFile = null;
    latestMaldiChartBase64 = '';
    latestMaldiCandidates = [];
    const resultPlaceholder = document.getElementById('maldi-result-placeholder');
    const matchResults = document.getElementById('maldi-match-results');
    const chartPlaceholder = document.getElementById('maldi-chart-placeholder');

    if (resultPlaceholder && matchResults) {
        resultPlaceholder.style.display = 'flex';
        resultPlaceholder.innerHTML = '<div class="result-info-text"><h3>等待匹配结果</h3><p>生成质谱图后，系统将自动匹配参考谱库。</p></div>';
        matchResults.style.display = 'none';
        matchResults.innerHTML = '';
    }

    if (chartPlaceholder) {
        chartPlaceholder.innerHTML = `
            <div class="chart-icon">📈</div>
            <div class="chart-info">
                <h4>质谱分析图</h4>
                <p>请上传 TXT 文件并生成质谱图</p>
                <p style="font-size: 12px; margin-top: 5px;">支持：TXT 格式</p>
            </div>
        `;
    }
    notifyDetectionState();
}

// 处理MALDI质谱图生成和匹配
function handleMaldiGenerate() {
    const maldiInput = document.getElementById('maldi-txt-input');
    const maldiBtn = document.getElementById('maldi-generate-btn');
    const chartPlaceholder = document.getElementById('maldi-chart-placeholder');
    const resultPlaceholder = document.getElementById('maldi-result-placeholder');
    const file = maldiInput && maldiInput.files && maldiInput.files[0];
    if (reportSavePending || reportExportPending || !maldiBtn || maldiBtn.dataset.loading === 'true') return;
    const error = maldiUploadError(file, maldiInput);
    if (error) {
        showError(error);
        return;
    }

    const revision = ++maldiEvidenceRevision;
    const controller = new AbortController();
    if (maldiRequestController) maldiRequestController.abort();
    maldiRequestController = controller;
    const isCurrent = function() {
        return revision === maldiEvidenceRevision && maldiInput.files[0] === file;
    };
    resetMaldiResultArea();
    closeDetectionReport();
    setButtonState(maldiBtn, true, '生成中...');
    chartPlaceholder.innerHTML = '<div class="loading-spinner"></div><p>正在生成质谱图...</p>';
    resultPlaceholder.innerHTML = '<div class="loading-spinner"></div><p>正在匹配菌种...</p>';
    const formData = new FormData();
    formData.append('file', file);
    fetch('/api/maldi/match', { method: 'POST', body: formData, signal: controller.signal })
        .then(response => response.json())
        .then(data => {
            if (!isCurrent()) return;
            if (!data.success) throw new Error(data.message || '匹配失败');
            latestMaldiFile = file;
            latestMaldiChartBase64 = data.comparison_plot || '';
            latestMaldiCandidates = Array.isArray(data.candidates) ? data.candidates : [];
            if (data.comparison_plot) {
                const img = document.createElement('img');
                img.src = 'data:image/png;base64,' + data.comparison_plot;
                img.alt = 'MALDI质谱对比图';
                img.style.width = '100%';
                img.style.height = '100%';
                img.style.objectFit = 'contain';
                img.style.borderRadius = 'var(--radius-sm)';
                chartPlaceholder.innerHTML = '';
                chartPlaceholder.appendChild(img);
            } else {
                chartPlaceholder.innerHTML = '<p>本次匹配未返回质谱图</p>';
            }
            displayMaldiMatchResults(latestMaldiCandidates);
        })
        .catch(error => {
            if (!isCurrent() || error.name === 'AbortError') return;
            showError(error.message || '质谱匹配失败，请重试');
            resetMaldiResultArea();
        })
        .finally(() => {
            if (maldiRequestController !== controller) return;
            maldiRequestController = null;
            setButtonState(maldiBtn, false, latestMaldiCandidates.length ? '重新生成' : '生成质谱图');
        });
}

function displayMaldiMatchResults(candidates) {
    const resultPlaceholder = document.getElementById('maldi-result-placeholder');
    const matchResults = document.getElementById('maldi-match-results');

    if (!candidates || candidates.length === 0) {
        resultPlaceholder.style.display = 'flex';
        resultPlaceholder.innerHTML = `
            <div class="result-icon">❌</div>
            <div class="result-info-text">
                <h4>未找到匹配结果</h4>
                <p>数据库中没有匹配的菌种</p>
            </div>
        `;
        matchResults.style.display = 'none';
        return;
    }

    // 隐藏占位符，显示结果
    resultPlaceholder.style.display = 'none';
    matchResults.style.display = 'block';

    // 构建Excel表格HTML
    let html = `
        <table class="maldi-results-table">
            <thead>
                <tr>
                    <th>序号</th>
                    <th>菌株中文名称</th>
                    <th>菌株英文名称</th>
                    <th>综合得分</th>
                    <th>余弦相似度</th>
                    <th>查询覆盖率</th>
                    <th>参考覆盖率</th>
                    <th>匹配峰数</th>
                </tr>
            </thead>
            <tbody>
    `;

    candidates.forEach((candidate, index) => {
        const rank = index + 1;
        const score = (candidate.score * 100).toFixed(2);
        const cosineSim = (candidate.cosine_sim * 100).toFixed(2);
        const queryCov = (candidate.query_coverage * 100).toFixed(2);
        const refCov = (candidate.ref_coverage * 100).toFixed(2);

        html += `
            <tr class="${rank === 1 ? 'top-match-row' : ''}">
                <td>${rank}</td>
                <td>${escapeHtml(candidate.strain_name || '未知菌种')}</td>
                <td>${escapeHtml(candidate.scientific_name || '-')}</td>
                <td class="score-cell">${score}%</td>
                <td>${cosineSim}%</td>
                <td>${queryCov}%</td>
                <td>${refCov}%</td>
                <td>${candidate.matched_count}</td>
            </tr>
        `;
    });

    html += `
            </tbody>
        </table>
    `;

    matchResults.innerHTML = html;
}

// ===== 16S RNA匹配功能 =====
function init16sMatching() {
    const rnaInput = document.getElementById('rna-sequence-input');
    const matchBtn = document.getElementById('rna-match-btn');
    const clearBtn = document.getElementById('rna-clear-btn');

    if (!rnaInput || !matchBtn || !clearBtn) return;

    // 匹配按钮
    matchBtn.addEventListener('click', handle16sMatch);

    // 清空按钮
    clearBtn.addEventListener('click', function() {
        rnaInput.value = '';
        rnaInput.dispatchEvent(new Event('input', { bubbles: true }));
    });

    // 输入变化时重置结果
    rnaInput.addEventListener('input', function() {
        sequenceEvidenceRevision += 1;
        if (sequenceRequestController) sequenceRequestController.abort();
        sequenceRequestController = null;
        reset16sResultArea();
        closeDetectionReport();
        setButtonState(matchBtn, false, '匹配');
    });
}

function reset16sResultArea() {
    latest16sMatchInfo = null;
    latest16sCandidates = [];
    latest16sQuerySequence = '';
    const resultPlaceholder = document.getElementById('rna-result-placeholder');
    const matchResults = document.getElementById('rna-match-results');

    if (resultPlaceholder && matchResults) {
        resultPlaceholder.style.display = 'flex';
        resultPlaceholder.innerHTML = '<div class="result-info-text"><h3>等待序列匹配</h3><p>输入序列并点击「匹配」，查看比对结果。</p></div>';
        matchResults.style.display = 'none';
        matchResults.innerHTML = '';
    }
    notifyDetectionState();
}

function handle16sMatch() {
    const rnaInput = document.getElementById('rna-sequence-input');
    const matchBtn = document.getElementById('rna-match-btn');
    const resultPlaceholder = document.getElementById('rna-result-placeholder');
    if (reportSavePending || reportExportPending || !matchBtn || matchBtn.dataset.loading === 'true') return;
    const sequence = rnaInput.value.trim();
    if (!sequence) {
        showError('请输入 16S RNA 序列');
        return;
    }
    const revision = ++sequenceEvidenceRevision;
    const controller = new AbortController();
    if (sequenceRequestController) sequenceRequestController.abort();
    sequenceRequestController = controller;
    const isCurrent = function() {
        return revision === sequenceEvidenceRevision && rnaInput.value.trim() === sequence;
    };
    reset16sResultArea();
    closeDetectionReport();
    setButtonState(matchBtn, true, '匹配中...');
    resultPlaceholder.innerHTML = '<div class="loading-spinner"></div><p>正在匹配菌种...</p>';
    const formData = new FormData();
    formData.append('sequence', sequence);
    formData.append('top_k', '5');
    fetch('/api/16s/match', { method: 'POST', body: formData, signal: controller.signal })
        .then(response => response.json())
        .then(data => {
            if (!isCurrent()) return;
            if (!data.success) throw new Error(data.message || '匹配失败');
            if (!data.query_info || typeof data.query_info.sequence !== 'string' || !data.query_info.sequence) {
                throw new Error('未收到实际查询序列，请重试');
            }
            latest16sCandidates = Array.isArray(data.candidates) ? data.candidates : [];
            latest16sMatchInfo = latest16sCandidates[0] || null;
            latest16sQuerySequence = data.query_info.sequence;
            display16sMatchResults(latest16sCandidates, data.query_info);
        })
        .catch(error => {
            if (!isCurrent() || error.name === 'AbortError') return;
            showError(error.message || '序列匹配失败，请重试');
            reset16sResultArea();
        })
        .finally(() => {
            if (sequenceRequestController !== controller) return;
            sequenceRequestController = null;
            setButtonState(matchBtn, false, '匹配');
        });
}

function display16sMatchResults(candidates, queryInfo) {
    const resultPlaceholder = document.getElementById('rna-result-placeholder');
    const matchResults = document.getElementById('rna-match-results');

    if (!candidates || candidates.length === 0) {
        resultPlaceholder.style.display = 'flex';
        resultPlaceholder.innerHTML = `
            <div class="result-icon">❌</div>
            <div class="result-info-text">
                <h4>未找到匹配结果</h4>
                <p>数据库中没有匹配的菌种</p>
            </div>
        `;
        matchResults.style.display = 'none';
        return;
    }

    // 隐藏占位符，显示结果
    resultPlaceholder.style.display = 'none';
    matchResults.style.display = 'block';

    // 构建Excel表格HTML
    let html = `
        <div class="rna-query-info">
            <strong>查询序列：</strong>${escapeHtml(queryInfo.preview || '')} (长度: ${Number(queryInfo.length) || 0} bp)
        </div>
        <table class="rna-results-table">
            <thead>
                <tr>
                    <th>序号</th>
                    <th>菌株中文名称</th>
                    <th>菌株英文名称</th>
                    <th>相似度</th>
                    <th>匹配长度</th>
                    <th>查询长度</th>
                    <th>参考长度</th>
                </tr>
            </thead>
            <tbody>
    `;

    candidates.forEach((candidate, index) => {
        const rank = index + 1;
        const similarity = (candidate.similarity * 100).toFixed(2);

        html += `
            <tr class="${rank === 1 ? 'top-match-row' : ''}">
                <td>${rank}</td>
                <td>${escapeHtml(candidate.strain_name || '未知菌种')}</td>
                <td>${escapeHtml(candidate.scientific_name || '-')}</td>
                <td class="score-cell">${similarity}%</td>
                <td>${candidate.match_length}</td>
                <td>${candidate.query_length}</td>
                <td>${candidate.ref_length}</td>
            </tr>
        `;
    });

    html += `
            </tbody>
        </table>
    `;

    matchResults.innerHTML = html;
}

// ===== 检测按钮功能 =====
function showDetectProgress(resultBox) {
    const timers = [];
    function render(text, note) {
        resultBox.innerHTML = '<div class="detect-progress" style="text-align:center; padding:30px;">' +
            '<div class="loading-spinner"></div>' +
            '<div style="margin-top:12px; font-size:15px; color:#2c3e50;">' + escapeHtml(text) + '</div>' +
            (note ? '<div style="margin-top:6px; font-size:12px; color:#95a5a6;">' + escapeHtml(note) + '</div>' : '') +
            '</div>';
    }
    render('正在上传图片并排队识别…');
    timers.push(setTimeout(function () {
        render('正在识别，约需 10~60 秒', '大图会先裁取培养皿并挑选菌落切片，请勿关闭页面');
    }, 2000));
    timers.push(setTimeout(function () {
        render('仍在识别中，请耐心等待…', '网络或服务器繁忙时可能更久，完成后会自动显示结果');
    }, 60000));
    return timers;
}

function clearDetectProgress(timers) {
    (timers || []).forEach(function (t) { clearTimeout(t); });
}

function friendlyErrorMessage(raw) {
    const text = raw || '';
    if (/无法连接我方|模型服务|未配置|知识库服务|HTTP 5/.test(text)) {
        return '识别服务暂时不可用，请稍后再试，或联系系统管理员';
    }
    return text;
}

function initDetectionButtons() {
    const detectBtn = document.getElementById('orb-detect-btn');
    const resultBox = document.getElementById('orb-result');

    if (!detectBtn || !resultBox) return;

    detectBtn.addEventListener('click', function() {
        if (reportSavePending || reportExportPending || detectBtn.dataset.loading === 'true') return;
        const imageInput = document.getElementById('image-input');
        const imageFile = imageInput && imageInput.files ? imageInput.files[0] : null;

        if (!imageFile) {
            showError('请先在“选择文件”中上传图片');
            return;
        }
        if (validatedImageFile !== imageFile || imageInput.dataset.validation !== 'ready') {
            showError('请等待图片校验完成，或重新选择完整图片');
            return;
        }

        const revision = imageEvidenceRevision;
        const controller = new AbortController();
        if (imageRequestController) imageRequestController.abort();
        imageRequestController = controller;
        const isCurrent = function() {
            return revision === imageEvidenceRevision && imageInput.files[0] === imageFile;
        };
        closeDetectionReport();
        latestOrbCandidates = [];
        latestDetectionSummary = '';
        latestSelectedStrainName = '';
        latestDetectionImageUrl = '';
        latestSelectedStrainConfidence = null;
        updateDetectedPreview('');
        const progressTimers = showDetectProgress(resultBox);
        imageProgressTimers = progressTimers;
        resultBox.dataset.state = 'busy';
        setButtonState(detectBtn, true, '检测中...');

        const formData = new FormData();
        formData.append('image', imageFile);

        fetch('/api/orb_detect', {
            method: 'POST',
            body: formData,
            signal: controller.signal
        })
            .then(response => {
                if (!isCurrent()) return null;
                if (response.status === 401) {
                    clearDetectProgress(progressTimers);
                    window.location.href = '/login';
                    throw new Error('登录已过期');
                }
                return response.json();
            })
            .then(data => {
                if (!isCurrent()) return;
                clearDetectProgress(progressTimers);
                if (!data.success) {
                    throw new Error(data.message || '智能检测失败');
                }

                const candidates = Array.isArray(data.candidates) ? data.candidates : [];
                if (candidates.length === 0) {
                    throw new Error('HwishAI 未返回候选菌种');
                }

                latestOrbCandidates = candidates;
                latestDetectionSummary = data.analysis_text || 'HwishAI 菌种识别已完成。';
                latestSelectedStrainName = data.recommended_strain_name || candidates[0].matched_strain_name || '';
                latestDetectionImageUrl = data.result_image_url || '';
                const topScore = candidates[0].effective_confidence;
                const topConfidence = Number(topScore !== undefined && topScore !== null
                    ? topScore
                    : (candidates[0].classifier_confidence || candidates[0].match_score || 0));
                latestSelectedStrainConfidence = Number.isFinite(topConfidence) ? topConfidence : null;

                resultBox.dataset.state = 'ready';
                resultBox.innerHTML = renderOrbCandidates(candidates, latestSelectedStrainName, data.input_risk, data.plate_crop, data.image_selection);
                updateDetectedPreview(latestDetectionImageUrl, data.image_selection);
                bindCandidateSelection();

                showSuccess('处理完成，请查看 HwishAI 候选菌种');
            })
            .catch(error => {
                clearDetectProgress(progressTimers);
                if (!isCurrent() || error.name === 'AbortError') return;
                const msg = friendlyErrorMessage(error.message || '智能检测失败');
                showError(msg);
                resultBox.dataset.state = 'error';
                resultBox.innerHTML = `<div style="text-align:center; padding:24px; color:#6b7280;">${escapeHtml(msg)}</div>`;
                latestOrbCandidates = [];
                latestDetectionSummary = '';
                latestSelectedStrainName = '';
                latestDetectionImageUrl = '';
                latestSelectedStrainConfidence = null;
                updateDetectedPreview('');
            })
            .finally(() => {
                clearDetectProgress(progressTimers);
                if (imageRequestController !== controller) return;
                imageRequestController = null;
                imageProgressTimers = [];
                setButtonState(detectBtn, false, '检测');
                setImageValidationState(validatedImageFile === imageInput.files[0] ? 'ready' : 'empty');
            });
    });
}

function renderOrbCandidates(candidates, selectedName, inputRisk, plateCrop, imageSelection) {
    const rows = (candidates || []).slice(0, 3).map((item, idx) => {
        const strainName = item.matched_strain_name || item.strain_name || `菌落${idx + 1}`;
        const checked = strainName === selectedName ? 'checked' : '';
        const effectiveScore = item.effective_confidence;
        const score = Number(effectiveScore !== undefined && effectiveScore !== null
            ? effectiveScore
            : (item.classifier_confidence || item.match_score || item.score || 0)) * 100;
        const lowConfidence = score < 50;
        const confidenceLabel = '模型相对匹配度';
        const latinName = escapeHtml(item.classifier_species_name || strainName);
        const knowledgeUrl = item.knowledge_url ? escapeHtml(item.knowledge_url) : '';
        const knowledgeEntry = knowledgeUrl
            ? `
                <div class="orb-candidate-knowledge">
                    <span class="orb-knowledge-hint">点此跳转</span>
                    <a class="orb-knowledge-link" href="${knowledgeUrl}" target="_blank" rel="noopener noreferrer" title="在新页面查看${escapeHtml(strainName)}的知识库详情">${latinName}</a>
                </div>
            `
            : `
                <div class="orb-candidate-knowledge unavailable">
                    <span class="orb-knowledge-hint">知识库暂无收录</span>
                    <span class="orb-candidate-metrics">${latinName}</span>
                </div>
            `;

        return `
            <div class="orb-candidate-item ${checked ? 'selected' : ''} ${lowConfidence ? 'low-confidence' : 'high-confidence'}" data-strain-name="${escapeHtml(strainName)}">
                <label class="orb-candidate-main">
                    <input type="radio" name="orb-candidate" value="${escapeHtml(strainName)}" ${checked}>
                    <div class="orb-candidate-text">
                        <div class="orb-candidate-name">${escapeHtml(strainName)}</div>
                        <div class="orb-candidate-sub">${escapeHtml(item.classifier_species_name || '')} · ${confidenceLabel} ${score.toFixed(2)}%${lowConfidence ? ' <span class="match-low-tag">低匹配</span>' : ''}</div>
                    </div>
                </label>
                ${knowledgeEntry}
            </div>
        `;
    }).join('');

    if (!rows) {
        return `
            <div class="orb-result-wrap">
                <div class="orb-result-title">HwishAI 候选菌种</div>
                <div class="orb-result-note">没有可展示的候选结果</div>
            </div>
        `;
    }

    // 输入有效性风险面板已随门禁一起下线（演示模式），保留空位以便后续启用
    const riskPanel = '';
    const cropNote = plateCrop && plateCrop.applied
        ? '培养皿已裁剪' + (plateCrop.needs_review ? '（建议复核裁剪范围）' : '') + ' · '
        : '';
    const sliceNote = imageSelection && imageSelection.applied
        ? `大图已切片并优先选取培养皿内部的孤立单菌落区域 · `
        : '';
    return `
        <div class="orb-result-wrap">
            <div class="orb-result-title">HwishAI 候选菌种（Top ${Math.min((candidates || []).length, 3)}）</div>
            ${riskPanel}
            <div class="orb-candidate-list">${rows}</div>
            <div class="orb-result-note">${sliceNote}${cropNote}当前选择：<strong>${escapeHtml(selectedName || '')}</strong></div>
        </div>
    `;
}

function bindCandidateSelection() {
    const radios = document.querySelectorAll('input[name="orb-candidate"]');
    radios.forEach(radio => {
        radio.addEventListener('change', function() {
            latestSelectedStrainName = this.value || '';

            // 同步所选候选的置信度（用于低置信度提醒）
            const matched = latestOrbCandidates.find(c => (c.matched_strain_name || c.strain_name || '') === this.value);
            if (matched) {
                const effectiveScore = matched.effective_confidence;
                const conf = Number(effectiveScore !== undefined && effectiveScore !== null
                    ? effectiveScore
                    : (matched.classifier_confidence || matched.match_score || matched.score || 0));
                latestSelectedStrainConfidence = Number.isFinite(conf) ? conf : null;
            }

            const allItems = document.querySelectorAll('.orb-candidate-item');
            allItems.forEach(el => {
                if (el.getAttribute('data-strain-name') === latestSelectedStrainName) {
                    el.classList.add('selected');
                } else {
                    el.classList.remove('selected');
                }
            });

            const note = document.querySelector('.orb-result-note strong');
            if (note) {
                note.textContent = latestSelectedStrainName;
            }
        });
    });
}

function escapeHtml(text) {
    return String(text || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// ===== 报告提醒：输入风险、低匹配或改名时建议补充 TOF / 16S =====
function getReportReminderState() {
    const strainInput = document.getElementById('report-field-strain-name');
    const editedName = (strainInput && strainInput.value.trim()) || '';
    const lowConf = latestSelectedStrainConfidence !== null && latestSelectedStrainConfidence < 0.5;
    // 输入有效性软风险已随门禁下线（演示模式）
    const inputRisk = false;
    const changed = !!editedName && !!latestSelectedStrainName && editedName !== latestSelectedStrainName.trim();
    const tofDone = !!latestMaldiFile;
    const seqDone = !!latest16sMatchInfo;
    return { lowConf, inputRisk, changed, editedName, tofDone, seqDone };
}

function updateReportReminder() {
    const box = document.getElementById('report-reminder');
    if (!box) return;

    const s = getReportReminderState();
    if (!s.lowConf && !s.inputRisk && !s.changed) {
        box.style.display = 'none';
        return;
    }

    const missing = [];
    if (!s.tofDone) missing.push('MALDI-TOF 质谱');
    if (!s.seqDone) missing.push('16S RNA 序列');
    if (missing.length === 0) {
        box.style.display = 'none';
        return;
    }

    const causes = [];
    if (s.lowConf) causes.push('所选菌种相对匹配度低于 50%');
    if (s.changed) causes.push('您在报告中修改了菌种名称');
    const why = causes.join('，且');

    box.innerHTML = '⚠️ ' + why + '，建议补充 <strong>' + missing.join('</strong> 和 <strong>') + '</strong> 数据以提高鉴定可靠性（提醒仅供参考，不影响录入）';
    box.style.display = 'block';
}

// ===== 全局事件处理 =====
function initReportActions() {
    const viewBtn = document.getElementById('view-report-btn');
    const closeBtn = document.getElementById('close-report-btn');
    const saveBtn = document.getElementById('save-report-btn');
    const exportPdfBtn = document.getElementById('export-report-pdf-btn');
    const modal = document.getElementById('report-modal');
    const reportContent = document.getElementById('report-content');

    if (!viewBtn || !modal || !reportContent) return;

    viewBtn.addEventListener('click', function() {
        if (reportSavePending || reportExportPending) return;
        if (imageRequestController || maldiRequestController || sequenceRequestController) {
            showError('请等待当前检测或匹配完成后再查看报告');
            return;
        }
        const imageInput = document.getElementById('image-input');
        const sampleCode = document.getElementById('sample-code');
        const collectDate = document.getElementById('collect-date');
        const fullLocation = document.getElementById('full_location');

        const imageFile = imageInput && imageInput.files ? imageInput.files[0] : null;

        if (!imageFile) {
            showError('请先上传样本图片');
            return;
        }
        if (imageFile !== validatedImageFile || imageInput.dataset.validation !== 'ready') {
            showError('请先选择并校验有效样本图片');
            return;
        }

        if (!latestSelectedStrainName) {
            showError('请先完成智能检测，并选择可信菌种');
            return;
        }

        if (reportImageURL) URL.revokeObjectURL(reportImageURL);
        const imageUrl = reportImageURL = URL.createObjectURL(imageFile);
        const snapshot = latestReportSnapshot = {
            image: imageFile, imageRevision: imageEvidenceRevision,
            maldiRevision: maldiEvidenceRevision, sequenceRevision: sequenceEvidenceRevision,
            maldiFile: latestMaldiFile, maldiChart: latestMaldiChartBase64,
            maldiCandidates: latestMaldiCandidates,
            sequence: latest16sQuerySequence, sequenceCandidates: latest16sCandidates
        };
        const maldiUrl = snapshot.maldiChart ? ('data:image/png;base64,' + snapshot.maldiChart) : '';
        const rnaSequence = snapshot.sequence;
        const rnaMatch = snapshot.sequenceCandidates[0];
        const archivedEvidence = ['样本原图'];
        if (snapshot.maldiFile) archivedEvidence.push('MALDI-TOF 原始 TXT 和匹配结果');
        if (snapshot.sequence) archivedEvidence.push('16S 实际查询序列和比对结果');
        const rnaSimilarity = rnaMatch ? Number(rnaMatch.similarity || 0) * 100 : 0;
        const rnaReportHtml = rnaMatch
            ? `
                <div class="report-item report-item-full">
                    <div class="report-item-label">16S RNA 匹配结果</div>
                    <div class="report-16s-card">
                        <div class="report-16s-primary">
                            <div>
                                <strong>${escapeHtml(rnaMatch.strain_name || '未知菌种')}</strong>
                                <span>${escapeHtml(rnaMatch.scientific_name || '-')}</span>
                            </div>
                            <em>${rnaSimilarity.toFixed(2)}%</em>
                        </div>
                        <dl class="report-16s-metrics">
                            <div><dt>最长匹配</dt><dd>${Number(rnaMatch.match_length || 0)} bp</dd></div>
                            <div><dt>查询长度</dt><dd>${Number(rnaMatch.query_length || rnaSequence.length || 0)} bp</dd></div>
                            <div><dt>参考长度</dt><dd>${Number(rnaMatch.ref_length || 0)} bp</dd></div>
                        </dl>
                        ${rnaSequence ? `
                            <div class="report-16s-sequence-wrap">
                                <span>本次查询序列</span>
                                <pre class="report-16s-sequence">${escapeHtml(rnaSequence)}</pre>
                            </div>
                        ` : ''}
                    </div>
                </div>
            `
            : `
                <div class="report-item report-item-full">
                    <div class="report-item-label">16S RNA 匹配结果</div>
                    <div class="report-item-value">未进行 16S RNA 序列匹配</div>
                </div>
            `;

        reportContent.innerHTML = `
            <div class="report-reminder" id="report-reminder" style="display: none; background: #fff8e1; border-left: 4px solid #f0ad4e; padding: 10px 12px; margin-bottom: 14px; color: #8a6d3b; font-size: 13px; border-radius: 4px; line-height: 1.6;"></div>
            <div class="report-item">
                <div class="report-item-label">样品编号（可编辑）</div>
                <input class="report-edit-input" id="report-field-sample-code" type="text" value="${escapeHtml((sampleCode && sampleCode.value.trim()) || '')}" placeholder="请输入样品编号">
            </div>
            <div class="report-item">
                <div class="report-item-label">采集日期（可编辑）</div>
                <input class="report-edit-input" id="report-field-collect-date" type="date" value="${escapeHtml((collectDate && collectDate.value) || '')}">
            </div>
            <div class="report-item report-item-full">
                <div class="report-item-label">来源（可编辑）</div>
                <input class="report-edit-input" id="report-field-source-location" type="text" value="${escapeHtml((fullLocation && fullLocation.value.trim()) || '')}" placeholder="例如：食品/乳制品/发酵乳">
            </div>
            <div class="report-item report-item-full">
                <div class="report-item-label">菌种名称（可编辑）</div>
                <input class="report-edit-input" id="report-field-strain-name" type="text" value="${escapeHtml(latestSelectedStrainName)}" placeholder="请输入菌种名称">
            </div>
            <div class="report-item report-item-full">
                <div class="report-item-label">HwishAI识别与软风险评估结论（可编辑）</div>
                <textarea class="report-edit-textarea" id="report-field-detection-result" placeholder="请输入或修改分析结论">${escapeHtml(latestDetectionSummary || '')}</textarea>
            </div>
            <div class="report-item">
                <div class="report-item-label">样本图片</div>
                <img class="report-thumb" src="${escapeHtml(imageUrl)}" alt="样本图片">
            </div>
            <div class="report-item">
                <div class="report-item-label">MALDI-TOF图谱</div>
                ${maldiUrl ? `<img class="report-thumb" src="${escapeHtml(maldiUrl)}" alt="MALDI图谱">` : '<div class="report-item-value">未生成质谱图</div>'}
            </div>
            ${rnaReportHtml}
            <div class="report-item report-item-full">
                <div class="report-item-label">本次随报告归档的检测资料</div>
                <div class="report-item-value">${archivedEvidence.join('、')}</div>
            </div>
        `;

        modal.style.display = 'flex';

        // 低置信度/改名提醒：监听菌种名称编辑并初始化提醒状态
        const strainNameEdit = document.getElementById('report-field-strain-name');
        if (strainNameEdit) {
            strainNameEdit.addEventListener('input', updateReportReminder);
        }
        updateReportReminder();
    });

    if (closeBtn) {
        closeBtn.addEventListener('click', function() {
            if (!reportSavePending && !reportExportPending) closeDetectionReport();
        });
    }

    modal.addEventListener('click', function(e) {
        if (e.target === modal && !reportSavePending && !reportExportPending) {
            closeDetectionReport();
        }
    });

    if (saveBtn) {
        saveBtn.addEventListener('click', async function() {
            if (reportSavePending || reportExportPending) return;
            const snapshot = latestReportSnapshot;
            if (!currentReportMatches(snapshot)) {
                showError('样本证据已变更，请重新检测并打开报告');
                return;
            }
            const read = function(id) {
                const input = document.getElementById(id);
                return input ? input.value.trim() : '';
            };
            const editedSampleCode = read('report-field-sample-code');
            const editedStrainName = read('report-field-strain-name');
            const editedDetectionResult = read('report-field-detection-result');
            if (!editedSampleCode || !editedStrainName) {
                showError(!editedSampleCode ? '请填写样品编号' : '请填写菌种名称');
                return;
            }
            const formData = new FormData();
            formData.append('sample_code', editedSampleCode);
            formData.append('collect_date', read('report-field-collect-date'));
            formData.append('source_location', read('report-field-source-location'));
            formData.append('strain_name', editedStrainName);
            formData.append('detection_result', editedDetectionResult);
            formData.append('image', snapshot.image);
            if (snapshot.maldiChart) {
                formData.append('maldi_image', base64ToFile(snapshot.maldiChart, 'maldi_chart.png'));
            }
            if (snapshot.maldiFile) {
                formData.append('maldi_txt', snapshot.maldiFile);
                formData.append('maldi_candidates', JSON.stringify(snapshot.maldiCandidates));
            }
            if (snapshot.sequence) {
                formData.append('sequence_16s', snapshot.sequence);
                formData.append('result_16s', JSON.stringify(snapshot.sequenceCandidates));
            }
            reportSavePending = true;
            setReportFieldsBusy(true);
            if (exportPdfBtn) exportPdfBtn.disabled = true;
            setButtonState(saveBtn, true, '检查编号...');
            try {
                const checkResponse = await fetch('/api/check_sample_code?sample_code=' + encodeURIComponent(editedSampleCode));
                if (!checkResponse.ok) throw new Error('无法检查样品编号，请稍后重试，尚未保存');
                const check = await checkResponse.json();
                if (!check || !check.success) throw new Error('无法检查样品编号，请稍后重试，尚未保存');
                if (!currentReportMatches(snapshot)) throw new Error('样本证据已变更，请重新打开报告');
                if (check.exists) {
                    const existing = check.existing || {};
                    const confirmed = window.confirm(
                        '样品编号 ' + editedSampleCode + ' 已存在以下记录：\n\n' +
                        '菌种名称：' + (existing.strain_name || '-') + '\n' +
                        '采集日期：' + (existing.collect_date || '-') + '\n' +
                        '来源位置：' + (existing.location || '-') + '\n' +
                        '上次检测：' + (existing.last_detect_time || '-') + '\n\n' +
                        '覆盖后，鉴定结论和归档资料将替换为本次报告中的内容。是否继续覆盖？'
                    );
                    if (!confirmed) return;
                }
                setButtonState(saveBtn, true, '录入中...');
                const response = await fetch('/api/save_detection_report', { method: 'POST', body: formData });
                const data = await response.json();
                if (!response.ok || !data.success) throw new Error(data.message || '录入失败');
                if (!currentReportMatches(snapshot)) return;
                const remindState = getReportReminderState();
                const remindText = ((remindState.lowConf || remindState.inputRisk || remindState.changed) && (!remindState.tofDone || !remindState.seqDone))
                    ? '，建议补充 TOF 与 16S 序列数据' : '';
                showSuccess(data.action === 'updated'
                    ? '已覆盖原记录并保存最新结果（编号：' + editedSampleCode + '）' + remindText
                    : '新记录已录入菌种数据库' + remindText);
                const savedEvidenceNote = document.getElementById('saved-evidence-note');
                const savedEvidenceLink = document.getElementById('saved-evidence-link');
                if (savedEvidenceNote && savedEvidenceLink) {
                    savedEvidenceNote.hidden = !data.evidence_url;
                    if (data.evidence_url) savedEvidenceLink.href = data.evidence_url;
                }
                // Keep the model candidate separate from the user-edited report conclusion.
                closeDetectionReport();
            } catch (error) {
                showError(error.message || '录入失败，请重试');
            } finally {
                reportSavePending = false;
                setReportFieldsBusy(false);
                if (exportPdfBtn) exportPdfBtn.disabled = false;
                setButtonState(saveBtn, false, '录入菌种数据库');
            }
        });
    }

    if (exportPdfBtn) {
        exportPdfBtn.addEventListener('click', function() {
            if (reportSavePending || reportExportPending) return;
            const snapshot = latestReportSnapshot;
            if (!currentReportMatches(snapshot)) {
                showError('样本证据已变更，请重新检测并打开报告');
                return;
            }
            const imageInput = document.getElementById('image-input');

            const imageFile = imageInput && imageInput.files ? imageInput.files[0] : null;
            if (!imageFile) {
                showError('请先上传样本图片');
                return;
            }

            const sampleCodeInput = document.getElementById('report-field-sample-code');
            const collectDateInput = document.getElementById('report-field-collect-date');
            const sourceLocationInput = document.getElementById('report-field-source-location');
            const strainNameInput = document.getElementById('report-field-strain-name');
            const detectionResultInput = document.getElementById('report-field-detection-result');

            const editedSampleCode = (sampleCodeInput && sampleCodeInput.value.trim()) || '';
            const editedCollectDate = (collectDateInput && collectDateInput.value) || '';
            const editedSourceLocation = (sourceLocationInput && sourceLocationInput.value.trim()) || '';
            const editedStrainName = (strainNameInput && strainNameInput.value.trim()) || '';

            const formData = new FormData();
            formData.append('sample_code', editedSampleCode);
            formData.append('collect_date', editedCollectDate);
            formData.append('source_location', editedSourceLocation);
            formData.append('strain_name', editedStrainName);
            formData.append('detection_result', (detectionResultInput && detectionResultInput.value.trim()) || '');
            formData.append('image', imageFile);

            if (snapshot.maldiChart) {
                formData.append('maldi_image', base64ToFile(snapshot.maldiChart, 'maldi_chart.png'));
            }
            formData.append('maldi_candidates', JSON.stringify(snapshot.maldiCandidates));
            formData.append('sequence_16s', snapshot.sequence);
            formData.append('result_16s', JSON.stringify(snapshot.sequenceCandidates[0] || null));

            reportExportPending = true;
            setReportFieldsBusy(true);
            if (saveBtn) saveBtn.disabled = true;
            setButtonState(exportPdfBtn, true, '导出中...');
            fetch('/api/export_detection_report_pdf', {
                method: 'POST',
                body: formData
            })
                .then(response => {
                    if (!response.ok) {
                        return response.json().then(data => {
                            throw new Error((data && data.message) || '导出PDF失败');
                        });
                    }
                    return response.blob();
                })
                .then(async blob => {
                    if (!currentReportMatches(snapshot)) return;
                    const downloadName = editedSampleCode
                        ? `菌种检测报告_${editedSampleCode}.pdf`
                        : '菌种检测报告.pdf';

                    if (window.showSaveFilePicker && window.isSecureContext) {
                        try {
                            const handle = await window.showSaveFilePicker({
                                suggestedName: downloadName,
                                types: [
                                    {
                                        description: 'PDF 文件',
                                        accept: { 'application/pdf': ['.pdf'] }
                                    }
                                ]
                            });
                            const writable = await handle.createWritable();
                            await writable.write(blob);
                            await writable.close();
                            showSuccess('PDF导出成功');
                            return;
                        } catch (pickerError) {
                            if (pickerError && pickerError.name === 'AbortError') {
                                return;
                            }
                        }
                    }

                    const link = document.createElement('a');
                    link.href = URL.createObjectURL(blob);
                    link.download = downloadName;
                    document.body.appendChild(link);
                    link.click();
                    document.body.removeChild(link);
                    URL.revokeObjectURL(link.href);
                    showSuccess('PDF导出成功');
                })
                .catch(error => {
                    showError(error.message || '导出PDF失败');
                })
                .finally(() => {
                    reportExportPending = false;
                    setReportFieldsBusy(false);
                    if (saveBtn) saveBtn.disabled = false;
                    setButtonState(exportPdfBtn, false, '导出PDF');
                });
        });
    }
}

function initGlobalEvents() {
    // 回车键提交支持
    document.addEventListener('keydown', function(e) {
        if (e.key === 'Enter' && e.target.tagName === 'INPUT' && e.target.type !== 'file') {
            e.preventDefault();
            const form = e.target.closest('form');
            if (form && form.id === 'detectionForm') {
                const detectBtn = form.querySelector('.detect-btn');
                if (detectBtn) {
                    detectBtn.click();
                }
            }
        }
    });

    // 页面卸载提示
    window.addEventListener('beforeunload', function(e) {
        const detectBtn = document.querySelector('.detect-btn');
        if (detectBtn && detectBtn.disabled) {
            e.preventDefault();
            e.returnValue = '检测正在进行中，确定要离开此页面吗？';
        }
    });
}

// ===== 工具函数 =====
function base64ToFile(base64, filename) {
    // 将 base64（不含 data: 前缀）转为 File 对象，用于上传质谱图 PNG
    const byteChars = atob(base64);
    const byteNumbers = new Array(byteChars.length);
    for (let i = 0; i < byteChars.length; i++) {
        byteNumbers[i] = byteChars.charCodeAt(i);
    }
    const byteArray = new Uint8Array(byteNumbers);
    return new File([byteArray], filename, { type: 'image/png' });
}

function showError(message) {
    // 移除现有的错误提示
    const existingToast = document.querySelector('.error-toast');
    if (existingToast) existingToast.remove();

    // 创建新的错误提示
    const toast = document.createElement('div');
    toast.className = 'error-toast';
    toast.innerHTML = `
        <div style="display: flex; align-items: center; gap: 10px;">
            <span style="font-size: 18px;">⚠️</span>
            <span>${escapeHtml(message)}</span>
        </div>
    `;

    // 添加样式
    Object.assign(toast.style, {
        position: 'fixed',
        top: '20px',
        right: '20px',
        background: '#dc3545',
        color: 'white',
        padding: '15px 20px',
        borderRadius: '6px',
        boxShadow: '0 4px 12px rgba(0,0,0,0.15)',
        zIndex: '9999',
        animation: 'slideIn 0.3s ease-out',
        maxWidth: '300px',
        wordWrap: 'break-word'
    });

    document.body.appendChild(toast);

    // 3秒后自动移除
    setTimeout(() => {
        toast.style.animation = 'fadeOut 0.3s ease-out';
        setTimeout(() => {
            if (toast.parentNode) {
                toast.remove();
            }
        }, 300);
    }, 3000);
}

function showSuccess(message) {
    // 移除现有的成功提示
    const existingToast = document.querySelector('.success-toast');
    if (existingToast) existingToast.remove();

    // 创建新的成功提示
    const toast = document.createElement('div');
    toast.className = 'success-toast';
    toast.innerHTML = `
        <div style="display: flex; align-items: center; gap: 10px;">
            <span style="font-size: 18px;">✅</span>
            <span>${escapeHtml(message)}</span>
        </div>
    `;

    // 添加样式
    Object.assign(toast.style, {
        position: 'fixed',
        top: '20px',
        right: '20px',
        background: '#28a745',
        color: 'white',
        padding: '15px 20px',
        borderRadius: '6px',
        boxShadow: '0 4px 12px rgba(0,0,0,0.15)',
        zIndex: '9999',
        animation: 'slideIn 0.3s ease-out',
        maxWidth: '300px',
        wordWrap: 'break-word'
    });

    document.body.appendChild(toast);

    // 3秒后自动移除
    setTimeout(() => {
        toast.style.animation = 'fadeOut 0.3s ease-out';
        setTimeout(() => {
            if (toast.parentNode) {
                toast.remove();
            }
        }, 300);
    }, 3000);
}

function setButtonState(button, isLoading, text) {
    if (!button) return;
    button.dataset.loading = String(isLoading);
    button.disabled = isLoading;
    button.innerHTML = text || button.innerHTML;
    button.style.opacity = isLoading ? '0.7' : '1';
    button.style.cursor = isLoading ? 'not-allowed' : 'pointer';
    notifyDetectionState();
}

function showFileInfo(input, prefix) {
    if (!input.files || input.files.length === 0) return;

    const fileName = input.files[0].name;
    const parent = input.parentNode;

    // 查找或创建文件信息显示区域
    let infoDiv = parent.querySelector('.file-info');
    if (!infoDiv) {
        infoDiv = document.createElement('div');
        infoDiv.className = 'file-info';
        parent.appendChild(infoDiv);
    }

    infoDiv.textContent = `${prefix}${fileName}`;
}

function previewSelectedImage(file, imageUrl) {
    const imageContent = document.querySelector('.image-preview-card .image-content');
    if (!imageContent || !file) return;

    imageContent.innerHTML = `
        <div class="preview-grid" id="preview-grid">
            <div class="preview-panel">
                <div class="preview-label">原始图片</div>
                <div class="image-container">
                    <img src="${imageUrl}" alt="样本图片" id="sample-image">
                </div>
            </div>
            <div class="preview-panel">
                <div class="preview-label preview-label-row"><span>检测后图片</span><span class="selected-image-confidence" id="selected-image-confidence"></span></div>
                <div class="image-container image-container-secondary">
                    <div class="preview-placeholder" id="detected-image-placeholder">检测后图片将在这里显示</div>
                    <img src="" alt="检测后图片" id="detected-image" style="display: none;">
                </div>
            </div>
        </div>
    `;

    latestDetectionImageUrl = '';
    updateDetectedPreview('');
}

function updateDetectedPreview(imageUrl, imageSelection) {
    const detectedImage = document.getElementById('detected-image');
    const placeholder = document.getElementById('detected-image-placeholder');
    const confidence = document.getElementById('selected-image-confidence');

    if (!detectedImage || !placeholder) return;

    if (imageUrl) {
        detectedImage.src = `${imageUrl}?t=${Date.now()}`;
        detectedImage.style.display = 'block';
        placeholder.style.display = 'none';
        if (confidence) {
            const rawScore = imageSelection && imageSelection.confidence;
            const score = rawScore === null || rawScore === undefined ? NaN : Number(rawScore);
            confidence.textContent = Number.isFinite(score)
                ? `模型相对匹配度 ${(score * 100).toFixed(2)}%`
                : '';
        }
    } else {
        detectedImage.removeAttribute('src');
        detectedImage.style.display = 'none';
        placeholder.style.display = 'flex';
        if (confidence) confidence.textContent = '';
    }
}

function showWelcomeMessage() {
    setTimeout(() => {
        const messages = [
            "欢迎使用菌种鉴定系统！",
            "请填写样本信息并上传图片进行检测",
            "系统支持多种检测方式，请按需使用"
        ];
        const randomMsg = messages[Math.floor(Math.random() * messages.length)];
        console.log(`%c${randomMsg}`, 'color: #2c7be5; font-size: 14px; font-weight: bold;');
    }, 1000);
}
