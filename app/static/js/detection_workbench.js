/* Presentation controls for the existing detection and report flow. */
(function () {
    'use strict';

    document.addEventListener('DOMContentLoaded', function () {
        const root = document.getElementById('detection-workbench');
        if (!root) return;

        const tabs = Array.from(root.querySelectorAll('[data-method-tab]'));
        const panels = Array.from(root.querySelectorAll('[data-method-panel]'));
        const note = document.getElementById('workbench-method-note');
        const imageInput = document.getElementById('image-input');
        const result = document.getElementById('orb-result');
        const status = document.getElementById('workbench-status');
        const statusText = document.getElementById('workbench-status-text');
        const selection = document.getElementById('workbench-selection');
        const reviewButton = document.getElementById('review-report-btn');
        const reportButton = document.getElementById('view-report-btn');
        const modal = document.getElementById('report-modal');
        const closeButton = document.getElementById('close-report-btn');
        const evidenceButtons = ['orb-detect-btn', 'maldi-generate-btn', 'rna-match-btn']
            .map(function (id) { return document.getElementById(id); }).filter(Boolean);
        const notes = {
            image: '上传培养皿或菌落图像，查看模型候选。',
            maldi: '生成质谱图，与本地参考谱库进行匹配。',
            sequence: '输入 16S 序列，补充样本的分子证据。'
        };

        function activateMethod(method, moveFocus) {
            tabs.forEach(function (tab) {
                const active = tab.dataset.methodTab === method;
                tab.setAttribute('aria-selected', String(active));
                tab.tabIndex = active ? 0 : -1;
                if (active && moveFocus) tab.focus();
            });
            panels.forEach(function (panel) {
                if (window.WorkspaceMotion) window.WorkspaceMotion.cancel(panel);
                panel.hidden = panel.dataset.methodPanel !== method;
                if (!panel.hidden && window.WorkspaceMotion) window.WorkspaceMotion.enter(panel);
            });
            note.textContent = notes[method] || notes.image;
        }

        tabs.forEach(function (tab, index) {
            tab.addEventListener('click', function () {
                activateMethod(tab.dataset.methodTab, false);
            });
            tab.addEventListener('keydown', function (event) {
                let next = index;
                if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
                else if (event.key === 'ArrowLeft') next = (index - 1 + tabs.length) % tabs.length;
                else if (event.key === 'Home') next = 0;
                else if (event.key === 'End') next = tabs.length - 1;
                else return;
                event.preventDefault();
                activateMethod(tabs[next].dataset.methodTab, true);
            });
        });

        root.querySelectorAll('[data-preview-view]').forEach(function (button) {
            button.addEventListener('click', function () {
                const processed = button.dataset.previewView === 'processed';
                root.classList.toggle('show-processed', processed);
                root.querySelectorAll('[data-preview-view]').forEach(function (viewButton) {
                    viewButton.setAttribute('aria-pressed', String(viewButton === button));
                });
            });
        });

        function syncStatus() {
            const validating = imageInput.dataset.validation === 'loading';
            const hasImage = imageInput.dataset.validation === 'ready'
                && Boolean(imageInput.files && imageInput.files.length);
            const recognizing = evidenceButtons.some(function (button) { return button.dataset.loading === 'true'; });
            const saving = typeof reportSavePending !== 'undefined' && reportSavePending;
            const exporting = typeof reportExportPending !== 'undefined' && reportExportPending;
            const hasImageCandidates = hasImage && typeof latestOrbCandidates !== 'undefined'
                && latestOrbCandidates.length > 0;
            const hasAuxiliaryResults = (typeof latestMaldiCandidates !== 'undefined' && latestMaldiCandidates.length > 0)
                || (typeof latest16sMatchInfo !== 'undefined' && Boolean(latest16sMatchInfo));
            const maldiInput = document.getElementById('maldi-txt-input');
            const sequenceInput = document.getElementById('rna-sequence-input');
            const hasEvidence = hasImage || Boolean(maldiInput && maldiInput.files.length)
                || Boolean(sequenceInput && sequenceInput.value.trim());
            const selectedName = hasImageCandidates && typeof latestSelectedStrainName !== 'undefined'
                ? latestSelectedStrainName : '';
            const errorVisible = imageInput.dataset.validation === 'error' || result.dataset.state === 'error';
            let state = 'empty';
            let label = '待上传';
            if (saving || exporting) {
                state = 'busy'; label = saving ? '录入中' : '导出中';
            } else if (validating) {
                state = 'busy'; label = '检查图片';
            } else if (recognizing) {
                state = 'busy'; label = '识别中';
            } else if (hasImageCandidates || hasAuxiliaryResults) {
                state = 'review'; label = '待复核';
            } else if (hasEvidence || errorVisible) {
                state = 'ready'; label = errorVisible ? '待重试' : '待识别';
            }
            status.dataset.state = state;
            statusText.textContent = label;
            imageInput.disabled = recognizing || saving || exporting;
            if (maldiInput) maldiInput.disabled = saving || exporting;
            if (sequenceInput) sequenceInput.disabled = saving || exporting;
            reviewButton.disabled = recognizing || validating || saving || exporting || !selectedName;
            reviewButton.title = selectedName ? '打开检测报告，复核后录入' : '请先完成图片检测并选择候选菌种';
            reportButton.disabled = recognizing || validating || saving || exporting;
            if (saving || exporting) selection.textContent = saving ? '正在录入当前报告，请稍候。' : '正在导出当前报告，请稍候。';
            else if (validating) selection.textContent = '正在检查图片内容，完成后即可检测。';
            else if (recognizing) selection.textContent = '识别进行中，结果返回后再复核报告。';
            else if (selectedName) selection.textContent = '当前候选：' + selectedName + ' · 待人工复核';
            else if (hasAuxiliaryResults) selection.textContent = '辅助匹配已返回，请结合图片候选复核后准备报告。';
            else selection.textContent = '完成图片检测后，复核候选与报告。';
        }

        imageInput.addEventListener('change', function () {
            root.querySelector('[data-preview-view="original"]').click();
            syncStatus();
        });
        root.addEventListener('change', syncStatus);
        root.addEventListener('input', syncStatus);
        document.addEventListener('detection:statechange', syncStatus);
        reviewButton.addEventListener('click', function () { reportButton.click(); });

        // Observe rendered results and the existing buttons rather than intercepting API calls.
        const observer = new MutationObserver(syncStatus);
        evidenceButtons.forEach(function (button) {
            observer.observe(button, { attributes: true, attributeFilter: ['data-loading'] });
        });
        ['orb-result', 'maldi-match-results', 'rna-match-results', 'rna-result-placeholder']
            .forEach(function (id) {
                const target = document.getElementById(id);
                if (target) observer.observe(target, { childList: true, subtree: true });
            });

        let reportWasOpen = false;
        let focusBeforeReport = null;
        new MutationObserver(function () {
            const open = modal.style.display !== 'none';
            if (open && !reportWasOpen) {
                focusBeforeReport = document.activeElement;
                closeButton.focus();
            } else if (!open && reportWasOpen && focusBeforeReport) {
                focusBeforeReport.focus();
            }
            reportWasOpen = open;
        }).observe(modal, { attributes: true, attributeFilter: ['style'] });
        modal.addEventListener('keydown', function (event) {
            if (event.key === 'Escape') {
                event.preventDefault(); closeButton.click();
            } else if (event.key === 'Tab') {
                const controls = Array.from(modal.querySelectorAll('button, input, textarea, select, a[href]'))
                    .filter(function (control) { return !control.disabled && control.getClientRects().length; });
                const first = controls[0];
                const last = controls[controls.length - 1];
                if (event.shiftKey && document.activeElement === first) {
                    event.preventDefault(); last.focus();
                } else if (!event.shiftKey && document.activeElement === last) {
                    event.preventDefault(); first.focus();
                }
            }
        });
        syncStatus();
    });
})();
