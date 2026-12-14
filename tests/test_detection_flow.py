# -*- coding: utf-8 -*-
"""测试用例：功能1 检测流程 + 报告录入/导出 + 功能2 菌种数据库 + 功能3 趋势分析。"""
import os
from pathlib import Path
import shutil
import subprocess
from html.parser import HTMLParser

import pytest

from conftest import multipart_image

pytestmark = pytest.mark.skipif(
    os.environ.get("HWISHAI_APP_ROLE") == "client",
    reason="本地检测流程用例在 vendor 模式运行",
)

SAMPLE_CODE = "TESTCASE_FLOW_001"


_BROWSER_REGRESSION_HARNESS = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function fixture() {
    const pending = [], probes = [], revoked = [], messages = [], ready = [];
    let doc;
    class Element {
        constructor(id) {
            this.id = id; this.dataset = {}; this.style = {display: 'none'};
            this.listeners = {}; this.files = []; this._value = ''; this.innerHTML = '';
            this.disabled = false; this.hidden = false; this.attributes = {}; this.classes = new Set();
            this.classList = {toggle: (key, on) => on ? this.classes.add(key) : this.classes.delete(key)};
            this.parentNode = {querySelector: () => elements['file-info']};
        }
        get value() { return this._value; }
        set value(value) { this._value = value; if (!value && ['image-input', 'maldi-txt-input'].includes(this.id)) this.files = []; }
        addEventListener(type, callback) { (this.listeners[type] ||= []).push(callback); }
        removeEventListener() {}
        dispatchEvent(event) {
            event.target ||= this;
            const results = (this.listeners[event.type] || []).map(callback => callback.call(this, event));
            if (event.bubbles && this !== elements['detection-workbench']) elements['detection-workbench'].dispatchEvent(event);
            return results;
        }
        emit(type) { return this.dispatchEvent({type, bubbles: true}); }
        click() { if (!this.disabled) return this.emit('click'); }
        appendChild(child) { this.child = child; }
        setAttribute(key, value) { this.attributes[key] = value; }
        removeAttribute(key) { delete this[key]; }
        focus() { doc.activeElement = this; }
        getClientRects() { return [{}]; }
    }
    const ids = ['detection-workbench', 'detectionForm', 'image-input', 'orb-detect-btn', 'orb-result',
        'image-content', 'file-info', 'sample-image', 'detected-image', 'detected-image-placeholder',
        'selected-image-confidence', 'maldi-txt-input', 'maldi-generate-btn', 'maldi-chart-placeholder',
        'maldi-result-placeholder', 'maldi-match-results', 'rna-sequence-input', 'rna-match-btn', 'rna-clear-btn',
        'rna-result-placeholder', 'rna-match-results', 'view-report-btn', 'close-report-btn', 'save-report-btn',
        'export-report-pdf-btn', 'report-modal', 'report-content', 'sample-code', 'collect-date', 'full_location',
        'report-field-sample-code', 'report-field-collect-date', 'report-field-source-location',
        'report-field-strain-name', 'report-field-detection-result', 'report-reminder',
        'workbench-method-note', 'workbench-status', 'workbench-status-text', 'workbench-selection', 'review-report-btn',
        'saved-evidence-note', 'saved-evidence-link'];
    const elements = Object.fromEntries(ids.map(id => [id, new Element(id)]));
    elements['maldi-txt-input'].dataset.maxBytes = String(2 * 1024 * 1024);
    elements['saved-evidence-note'].hidden = true;
    const tabs = ['image', 'maldi', 'sequence'].map(method => { const el = new Element('tab-' + method); el.dataset.methodTab = method; return el; });
    const panels = ['image', 'maldi', 'sequence'].map(method => { const el = new Element('panel-' + method); el.dataset.methodPanel = method; el.hidden = method !== 'image'; return el; });
    const views = ['original', 'processed'].map(view => { const el = new Element(view); el.dataset.previewView = view; return el; });
    const root = elements['detection-workbench'];
    root.querySelectorAll = selector => ({'[data-method-tab]': tabs, '[data-method-panel]': panels, '[data-preview-view]': views}[selector] || []);
    root.querySelector = () => views[0];
    const reportFields = ids.filter(id => id.startsWith('report-field-')).map(id => elements[id]);
    doc = {
        getElementById: id => elements[id] || null,
        querySelector: selector => selector === '.image-preview-card .image-content' ? elements['image-content'] : null,
        querySelectorAll: selector => selector.startsWith('#report-content') ? reportFields : [],
        addEventListener: (type, callback) => {
            if (type === 'DOMContentLoaded') ready.push(callback);
            else (doc.listeners[type] ||= []).push(callback);
        },
        dispatchEvent: event => (doc.listeners[event.type] || []).forEach(callback => callback(event)),
        createElement: tag => new Element(tag), listeners: {}, activeElement: root
    };
    let urlCounter = 0;
    const context = vm.createContext({document: doc, console, AbortController,
        Image: class { constructor() { probes.push(this); this.naturalWidth = 100; this.naturalHeight = 100; } },
        Event: class { constructor(type, options = {}) { this.type = type; Object.assign(this, options); } },
        CustomEvent: class { constructor(type) { this.type = type; } },
        MutationObserver: class { constructor(callback) { this.callback = callback; } observe() {} },
        URL: {createObjectURL: () => 'blob:fixture-' + ++urlCounter, revokeObjectURL: url => revoked.push(url)},
        atob: data => Buffer.from(data, 'base64').toString('binary'),
        File: class { constructor(parts, name, options) { this.parts = parts; this.name = name; this.type = options.type; } },
        FormData: class { constructor() { this.values = new Map(); } append(key, value) { this.values.set(key, value); } get(key) { return this.values.get(key); } },
        setTimeout: () => 1, clearTimeout: () => {},
        fetch: (url, options = {}) => new Promise((resolve, reject) => pending.push({url, options, resolve, reject})),
        window: {location: {}, confirm: () => true},
    });
    const run = code => vm.runInContext(code, context);
    run(fs.readFileSync('app/static/js/ai_detection.js', 'utf8'));
    context.messages = messages;
    run('showError = message => messages.push(message); showSuccess = message => messages.push(message);');
    run('initFormValidation(); initDetectionButtons(); initMaldiUpload(); init16sMatching(); initReportActions();');
    const file = (name, size = 100) => ({name, size});
    const choose = image => { elements['image-input'].files = image ? [image] : []; elements['image-input'].emit('change'); };
    const validImage = name => { const image = file(name); choose(image); probes.at(-1).onload(); return image; };
    const respond = (request, data, ok = true) => request.resolve({ok, status: ok ? 200 : 500, json: async () => data});
    const openReport = () => {
        run("latestOrbCandidates = [{matched_strain_name: 'candidate'}]; latestSelectedStrainName = 'candidate';");
        elements['view-report-btn'].click();
        elements['report-field-sample-code'].value = 'fixture-sample';
        elements['report-field-strain-name'].value = 'reviewed-candidate';
    };
    const startWorkbench = () => {
        run(fs.readFileSync('app/static/js/detection_workbench.js', 'utf8'));
        ready.at(-1)();
    };
    return {elements, tabs, panels, views, run, context, pending, probes, revoked, messages, file, choose, validImage, respond, openReport, startWorkbench};
}
const settle = () => new Promise(resolve => setImmediate(resolve));
const candidate = name => ({matched_strain_name: name, classifier_confidence: .8});
const cases = {
    async image_race() {
        const f = fixture();
        f.validImage('first.jpg'); f.elements['orb-detect-btn'].click();
        const first = f.pending[0];
        f.validImage('second.jpg');
        f.respond(first, {success: true, candidates: [candidate('old')], recommended_strain_name: 'old'});
        await settle();
        assert.equal(f.run('latestOrbCandidates.length'), 0);
        assert.equal(f.elements['orb-detect-btn'].dataset.loading, 'false');
        f.elements['orb-detect-btn'].click();
        f.respond(f.pending[1], {success: true, candidates: [candidate('current')], recommended_strain_name: 'current'});
        await settle();
        assert.equal(f.run('latestSelectedStrainName'), 'current');
    },
    async sequence_race() {
        const f = fixture(), input = f.elements['rna-sequence-input'];
        input.value = 'AAAA'; input.emit('input'); f.run('handle16sMatch()');
        input.value = 'CCCC'; input.emit('input');
        f.respond(f.pending[0], {success: true, candidates: [{strain_name: 'old'}], query_info: {sequence: 'AAAA', preview: 'AAAA', length: 4}});
        await settle();
        assert.equal(f.run('latest16sMatchInfo'), null);
        assert.equal(f.elements['rna-match-btn'].dataset.loading, 'false');
        f.run('handle16sMatch()');
        f.respond(f.pending[1], {success: true, candidates: [{strain_name: 'current', similarity: .9}], query_info: {sequence: 'CCCC', preview: '<unsafe>', length: 4}});
        await settle();
        assert.equal(f.run('latest16sQuerySequence'), 'CCCC');
        assert.ok(f.elements['rna-match-results'].innerHTML.includes('&lt;unsafe&gt;'));
        input.value = 'GGGG'; input.emit('input');
        assert.equal(f.run('latest16sMatchInfo'), null);
        f.elements['rna-clear-btn'].click(); assert.equal(input.value, '');
    },
    async maldi_race() {
        const f = fixture(), input = f.elements['maldi-txt-input'];
        input.files = [f.file('first.txt')]; input.emit('change'); f.run('handleMaldiGenerate()');
        input.files = [f.file('invalid.csv')]; input.emit('change');
        f.respond(f.pending[0], {success: true, comparison_plot: 'old-chart', candidates: [{strain_name: 'old'}]});
        await settle();
        assert.equal(f.run('latestMaldiCandidates.length'), 0);
        assert.equal(f.run('latestMaldiChartBase64'), '');
        assert.equal(f.run('latestMaldiFile'), null);
        assert.equal(f.elements['maldi-generate-btn'].dataset.loading, 'false');
        f.run('handleMaldiGenerate()'); assert.equal(f.pending.length, 1);
    },
    async image_validation() {
        const f = fixture();
        f.choose(f.file('empty.jpg', 0)); assert.equal(f.elements['image-input'].dataset.validation, 'error');
        f.choose(f.file('large.jpg', 20 * 1024 * 1024)); assert.equal(f.probes.length, 0);
        f.choose(f.file('damaged.jpg')); f.probes.at(-1).onerror();
        assert.equal(f.run('validatedImageFile'), null);
        f.choose(f.file('superseded.jpg')); const oldProbe = f.probes.at(-1);
        const current = f.file('current.jpg'); f.choose(current); oldProbe.onload();
        assert.equal(f.run('validatedImageFile'), null);
        f.probes.at(-1).onload(); assert.equal(f.run('validatedImageFile'), current);
        f.openReport(); assert.equal(f.elements['report-modal'].style.display, 'flex');
        f.choose(null);
        assert.equal(f.run('latestOrbCandidates.length'), 0);
        assert.equal(f.run('latestReportSnapshot'), null);
        assert.equal(f.elements['report-content'].innerHTML, '');
        assert.equal(f.elements['report-modal'].style.display, 'none');
        assert.equal(f.elements['orb-detect-btn'].disabled, true);
        assert.ok(f.revoked.length >= 3);
    },
    async report_waits_for_auxiliary_results() {
        const f = fixture(); f.validImage('report.jpg'); f.openReport();
        f.run('closeDetectionReport()'); f.startWorkbench();
        const input = f.elements['rna-sequence-input']; input.value = 'ACGTACGT'; input.emit('input');
        f.run('handle16sMatch()');
        assert.equal(f.elements['view-report-btn'].disabled, true);
        assert.equal(f.elements['review-report-btn'].disabled, true);
        // Also guard a dispatched handler if presentation controls are bypassed.
        f.elements['view-report-btn'].listeners.click[0]();
        assert.equal(f.elements['report-modal'].style.display, 'none');
        assert.equal(f.run('latestReportSnapshot'), null);
        f.respond(f.pending[0], {success: true, candidates: [{strain_name: 'current-sequence-result', similarity: .9}],
            query_info: {sequence: 'ACGTACGT', preview: 'ACGTACGT', length: 8}});
        await settle();
        assert.equal(f.elements['view-report-btn'].disabled, false);
        assert.equal(f.elements['review-report-btn'].disabled, false);
        f.elements['review-report-btn'].click();
        assert.equal(f.elements['report-modal'].style.display, 'flex');
        assert.ok(f.elements['report-content'].innerHTML.includes('current-sequence-result'));
        assert.ok(f.elements['report-content'].innerHTML.includes('ACGTACGT'));
        assert.equal(f.run('currentReportMatches(latestReportSnapshot)'), true);
    },
    async report_double_submit() {
        const f = fixture(); f.validImage('report.jpg'); f.openReport();
        const save = f.elements['save-report-btn'].listeners.click[0];
        const firstSave = save(); await save();
        assert.equal(f.pending.length, 1); assert.equal(f.elements['save-report-btn'].disabled, true);
        f.respond(f.pending[0], {success: true, exists: false}); await settle();
        assert.equal(f.pending.length, 2); await save(); assert.equal(f.pending.length, 2);
        f.respond(f.pending[1], {success: true, action: 'created'}); await firstSave;
        assert.equal(f.run('reportSavePending'), false);
        assert.equal(f.elements['report-modal'].style.display, 'none');
    },
    async report_archives_completed_evidence() {
        const f = fixture();
        const image = f.validImage('report.jpg');
        const tofInput = f.elements['maldi-txt-input'];
        const limit = Number(tofInput.dataset.maxBytes);
        tofInput.files = [f.file('too-large.txt', limit + 1)]; tofInput.emit('change');
        assert.equal(tofInput.files.length, 0);
        assert.ok(f.messages.at(-1).includes('不超过 2 MB'));
        const tofFile = f.file('original.txt', limit);
        tofInput.files = [tofFile]; tofInput.emit('change'); f.run('handleMaldiGenerate()');
        const tofCandidates = [{strain_name: 'spectrum fixture', score: .8}];
        assert.equal(f.pending[0].options.body.get('file'), tofFile);
        f.respond(f.pending[0], {success: true, comparison_plot: 'AA==', candidates: tofCandidates});
        await settle();
        const sequenceInput = f.elements['rna-sequence-input'];
        sequenceInput.value = '>fixture header\nacgt'; sequenceInput.emit('input'); f.run('handle16sMatch()');
        const sequenceCandidates = [{strain_name: 'sequence fixture A', similarity: .9},
            {strain_name: 'sequence fixture B', similarity: .6}];
        f.respond(f.pending[1], {success: true, candidates: sequenceCandidates,
            query_info: {sequence: 'ACGT', preview: 'ACGT', length: 4}});
        await settle();
        f.openReport();
        assert.ok(f.elements['report-content'].innerHTML.includes('MALDI-TOF 原始 TXT 和匹配结果'));
        const saving = f.elements['save-report-btn'].listeners.click[0]();
        f.respond(f.pending[2], {success: true, exists: false}); await settle();
        const body = f.pending[3].options.body;
        assert.equal(body.get('image'), image);
        assert.equal(body.get('maldi_txt'), tofFile);
        assert.equal(body.get('maldi_image').name, 'maldi_chart.png');
        assert.deepEqual(JSON.parse(body.get('maldi_candidates')), tofCandidates);
        assert.equal(body.get('sequence_16s'), 'ACGT');
        assert.deepEqual(JSON.parse(body.get('result_16s')), sequenceCandidates);
        f.respond(f.pending[3], {success: true, action: 'created', evidence_url: '/strain_db/1/evidence'});
        await saving;
        assert.equal(f.elements['saved-evidence-note'].hidden, false);
        assert.equal(f.elements['saved-evidence-link'].href, '/strain_db/1/evidence');
    },
    async report_preflight_failure() {
        for (const failure of ['network', 'http', 'payload', 'cancel']) {
            const f = fixture(); f.validImage('report.jpg'); f.openReport();
            if (failure === 'cancel') f.context.window.confirm = () => false;
            const saving = f.elements['save-report-btn'].listeners.click[0]();
            if (failure === 'network') f.pending[0].reject(new Error('offline'));
            else f.respond(f.pending[0], {success: failure !== 'payload', exists: true}, failure !== 'http');
            await saving;
            assert.equal(f.pending.length, 1, failure + ' must not POST');
            assert.equal(f.run('reportSavePending'), false);
            assert.equal(f.elements['save-report-btn'].disabled, false);
            assert.equal(f.elements['report-modal'].style.display, 'flex');
        }
    },
    async replacement_clears_auxiliary() {
        const f = fixture(); f.validImage('first.jpg');
        const input = f.elements['rna-sequence-input']; input.value = 'AAAA'; input.emit('input');
        const spectrum = f.file('spectrum.txt'); f.elements['maldi-txt-input'].files = [spectrum];
        f.run('handle16sMatch()');
        f.validImage('second.jpg');
        f.respond(f.pending[0], {success: true, candidates: [{strain_name: 'old'}], query_info: {sequence: 'AAAA', preview: 'AAAA', length: 4}});
        await settle();
        assert.equal(f.run('latest16sMatchInfo'), null);
        assert.equal(f.elements['rna-match-btn'].dataset.loading, 'false');
        assert.equal(input.value, 'AAAA');
        assert.equal(f.elements['maldi-txt-input'].files[0], spectrum);
    },
    async workbench_states_and_tabs() {
        const f = fixture(); f.startWorkbench();
        const label = () => f.elements['workbench-status-text'].textContent;
        assert.equal(label(), '待上传');
        f.choose(f.file('sample.jpg')); assert.equal(label(), '检查图片');
        f.probes.at(-1).onload(); assert.equal(label(), '待识别');
        f.views[1].click(); assert.equal(f.elements['detection-workbench'].classes.has('show-processed'), true);
        f.tabs[2].click(); assert.equal(f.panels[2].hidden, false); assert.equal(f.panels[0].hidden, true);
        f.elements['rna-sequence-input'].value = 'AAAA';
        f.tabs[0].click(); f.tabs[2].click(); assert.equal(f.elements['rna-sequence-input'].value, 'AAAA');
        f.elements['orb-detect-btn'].click(); assert.equal(label(), '识别中');
        f.respond(f.pending[0], {success: true, candidates: [candidate('current')], recommended_strain_name: 'current'});
        await settle(); assert.equal(label(), '待复核');
        assert.equal(f.elements['review-report-btn'].disabled, false);
    }
};
cases[process.argv[1]]().then(() => console.log('PASS ' + process.argv[1])).catch(error => { console.error(error); process.exitCode = 1; });
"""


@pytest.mark.parametrize("scenario", (
    "image_race", "sequence_race", "maldi_race", "image_validation",
    "report_double_submit", "report_archives_completed_evidence", "report_preflight_failure", "replacement_clears_auxiliary",
    "report_waits_for_auxiliary_results",
    "workbench_states_and_tabs",
))
def test_browser_evidence_and_report_regressions(scenario):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for browser interaction regression tests")
    result = subprocess.run(
        [node, "-e", _BROWSER_REGRESSION_HARNESS, scenario],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr


class _DetectionElements(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        element_id = attrs.get("id")
        if element_id:
            assert element_id not in self.ids, f"duplicate page id: {element_id}"
            self.ids[element_id] = (tag, attrs)


class TestDetectionWorkbenchLayout:
    def test_workbench_retains_controls_and_defaults_to_image(self, super_client):
        response = super_client.get("/ai_detection")
        assert response.status_code == 200
        page = _DetectionElements()
        html = response.get_data(as_text=True)
        page.feed(html)
        for element_id in (
            "detectionForm", "image-input", "sample-code", "collect-date",
            "class_general", "class_levelone", "class_leveltwo", "full_location",
            "orb-detect-btn", "orb-result", "view-report-btn", "review-report-btn",
            "report-modal", "report-content", "close-report-btn", "save-report-btn",
            "export-report-pdf-btn", "maldi-txt-input", "maldi-generate-btn",
            "maldi-chart-placeholder", "maldi-result-placeholder", "maldi-match-results",
            "rna-sequence-input", "rna-match-btn", "rna-clear-btn",
            "rna-result-placeholder", "rna-match-results",
        ):
            assert element_id in page.ids
        assert page.ids["method-image-tab"][1]["aria-selected"] == "true"
        assert "hidden" not in page.ids["method-image-panel"][1]
        assert "hidden" in page.ids["method-maldi-panel"][1]
        assert "hidden" in page.ids["method-sequence-panel"][1]
        assert "disabled" in page.ids["review-report-btn"][1]
        assert "disabled" not in page.ids["view-report-btn"][1]
        assert 'id="workbench-status-text">待上传</span>' in html
        assert "js/detection_workbench.js" in html

    def test_client_template_keeps_image_and_report_without_local_methods(
            self, app, super_client, monkeypatch):
        monkeypatch.setitem(app.config, "APP_ROLE", "client")
        response = super_client.get("/ai_detection")
        assert response.status_code == 200
        page = _DetectionElements()
        page.feed(response.get_data(as_text=True))
        for element_id in ("image-input", "orb-detect-btn", "view-report-btn", "report-modal"):
            assert element_id in page.ids
        for element_id in ("method-maldi-tab", "method-sequence-tab", "maldi-txt-input",
                           "rna-sequence-input", "method-maldi-panel", "method-sequence-panel"):
            assert element_id not in page.ids


@pytest.fixture()
def cleanup_report_sample(app):
    """报告流程用例结束删除测试样品。"""
    yield
    from app.extensions import db
    from app.models.sample import Sample
    with app.app_context():
        sample = Sample.query.filter_by(sample_code=SAMPLE_CODE).first()
        if sample:
            db.session.delete(sample)
            db.session.commit()


class TestOrbDetectWeb:
    def test_location_data_returns_hierarchy(self, super_client):
        resp = super_client.get("/api/location_data")
        assert resp.status_code == 200
        assert isinstance(resp.get_json(), dict)

    def test_invalid_file_rejected(self, super_client):
        resp = super_client.post(
            "/api/orb_detect",
            data={"image": (__import__("io").BytesIO(b"not-an-image"), "bad.txt")},
            content_type="multipart/form-data",
        )
        assert resp.status_code == 200
        assert resp.get_json()["success"] is False

    @pytest.mark.inference
    def test_detect_returns_candidates(self, super_client, tiny_image):
        """上传真实图片走完整识别管线，返回网页所需全部字段。"""
        resp = super_client.post("/api/orb_detect", data=multipart_image(tiny_image))
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["success"] is True
        assert data["accepted"] is True
        assert 1 <= len(data["candidates"]) <= 3
        first = data["candidates"][0]
        for key in ("rank", "matched_strain_name", "classifier_species_name",
                    "classifier_confidence", "effective_confidence", "match_score",
                    "recognition_model"):
            assert key in first
        assert data["result_image_url"].startswith("/static/results/")
        assert "plate_crop" in data and "image_selection" in data

    @pytest.mark.inference
    def test_detect_writes_detect_submit_log(self, app, super_client, tiny_image):
        from app.models.user import AuditLog
        super_client.post("/api/orb_detect", data=multipart_image(tiny_image))
        with app.app_context():
            rows = AuditLog.query.filter_by(action="detect_submit").order_by(
                AuditLog.id.desc()).limit(1).all()
        assert rows
        assert "Top1=" in rows[0].detail


class TestReportFlow:
    def test_report_create_check_update(self, app, super_client, cleanup_report_sample):
        resp = super_client.post(
            "/api/save_detection_report",
            data={"sample_code": SAMPLE_CODE, "collect_date": "2026-01-15",
                  "source_location": "测试地点", "strain_name": "测试菌种"},
        )
        assert resp.get_json()["success"] is True
        assert resp.get_json()["action"] == "created"

        resp = super_client.get(
            "/api/check_sample_code", query_string={"sample_code": SAMPLE_CODE}
        )
        data = resp.get_json()
        assert data["exists"] is True
        assert data["existing"]["strain_name"] == "测试菌种"

        resp = super_client.post(
            "/api/save_detection_report",
            data={"sample_code": SAMPLE_CODE, "collect_date": "2026-01-16",
                  "source_location": "测试地点", "strain_name": "更新菌种"},
        )
        assert resp.get_json()["success"] is True
        assert resp.get_json()["action"] == "updated"

    def test_report_missing_code_rejected(self, super_client):
        resp = super_client.post(
            "/api/save_detection_report",
            data={"sample_code": "", "strain_name": "x"},
        )
        assert resp.get_json()["success"] is False

    def test_export_pdf(self, super_client, tiny_image, cleanup_report_sample):
        from app.services.report_pdf import _get_pdf_chinese_font_name
        if not _get_pdf_chinese_font_name():
            pytest.skip("本机无中文字体，跳过 PDF 用例")
        # 先保证样品存在
        super_client.post(
            "/api/save_detection_report",
            data={"sample_code": SAMPLE_CODE, "collect_date": "2026-01-15",
                  "source_location": "测试地点", "strain_name": "测试菌种"},
        )

        resp = super_client.post(
            "/api/export_detection_report_pdf",
            data={
                "sample_code": SAMPLE_CODE,
                "collect_date": "2026-01-15",
                "source_location": "测试地点",
                "strain_name": "测试菌种",
                "detection_result": "测试结论",
                "image": (__import__("io").BytesIO(tiny_image), "test.jpg"),
            },
            content_type="multipart/form-data",
        )
        assert resp.status_code == 200
        assert resp.headers["Content-Type"] == "application/pdf"
        assert resp.data[:4] == b"%PDF"

    def test_report_audit_logged(self, app, super_client, cleanup_report_sample):
        super_client.post(
            "/api/save_detection_report",
            data={"sample_code": SAMPLE_CODE, "collect_date": "2026-01-15",
                  "source_location": "测试地点", "strain_name": "测试菌种"},
        )
        from app.models.user import AuditLog
        with app.app_context():
            rows = AuditLog.query.filter_by(action="report_save").order_by(
                AuditLog.id.desc()).limit(1).all()
        assert rows
        assert SAMPLE_CODE in rows[0].detail


class TestStrainDb:
    def test_list_page(self, super_client):
        resp = super_client.get("/strain_db/")
        assert resp.status_code == 200

    def test_edit_sample(self, app, super_client, temp_sample):
        sample = temp_sample("TESTCASE_EDIT", collect_location="地点A")
        resp = super_client.post(
            f"/strain_db/edit/{sample.id}",
            data={"sample_code": sample.sample_code, "collector": "张三",
                  "collect_location": "地点B"},
        )
        assert resp.status_code == 200
        assert resp.get_json()["success"] is True
        assert resp.get_json()["data"]["collect_location"] == "地点B"

    def test_delete_sample(self, app, super_client, temp_sample):
        sample = temp_sample("TESTCASE_DEL")
        resp = super_client.post(f"/strain_db/delete/{sample.id}")
        assert resp.status_code == 200
        assert resp.get_json()["success"] is True


class TestMaldiModule:
    """独立 MALDI 页面已移除；匹配接口与检测页内嵌面板保留（仅 vendor）。"""

    def test_standalone_page_removed(self, super_client):
        assert super_client.get("/maldi_matching").status_code == 404

    def test_match_apis_still_exist(self, app):
        rules = {rule.rule for rule in app.url_map.iter_rules()}
        assert "/api/maldi/match" in rules
        assert "/api/16s/match" in rules

    def test_detection_page_contains_maldi_panels(self, super_client):
        html = super_client.get("/ai_detection").get_data(as_text=True)
        assert "MALDI-TOF质谱图" in html
        assert "16S RNA序列" in html

    def test_sidebar_has_no_maldi_link(self, super_client):
        html = super_client.get("/ai_detection").get_data(as_text=True)
        assert 'href="/maldi_matching"' not in html


class TestAnalysis:
    def test_analysis_page(self, super_client):
        assert super_client.get("/analysis/").status_code == 200

    def test_analysis_data(self, super_client):
        resp = super_client.get("/analysis/data",
                                  query_string={"type": "strain", "granularity": "day"})
        assert resp.status_code == 200
        data = resp.get_json()
        assert "labels" in data
        assert "datasets" in data

    def test_end_date_includes_entire_day(self, super_client, temp_sample):
        from datetime import datetime

        for suffix, timestamp in [
            ("before", datetime(2099, 8, 15, 23, 59, 59)),
            ("midnight", datetime(2099, 8, 16)),
            ("daytime", datetime(2099, 8, 16, 15, 30)),
            ("last", datetime(2099, 8, 16, 23, 59, 59, 999999)),
            ("after", datetime(2099, 8, 17)),
        ]:
            temp_sample("ANALYSIS_BOUNDARY_" + suffix,
                        final_strain_name="BoundaryFixture", last_detect_time=timestamp)

        response = super_client.get("/analysis/data", query_string={
            "start_date": "2099-08-16", "end_date": "2099-08-16",
        })
        assert response.status_code == 200
        assert response.get_json() == {
            "labels": ["2099-08-16"],
            "datasets": [{"label": "BoundaryFixture", "data": [3]}],
        }

        end_only = super_client.get("/analysis/data", query_string={"end_date": "2099-08-16"})
        assert end_only.status_code == 200
        data = end_only.get_json()
        boundary = next(row for row in data["datasets"] if row["label"] == "BoundaryFixture")
        assert sum(boundary["data"]) == 4
        assert "2099-08-17" not in data["labels"]

    @pytest.mark.parametrize("dates", [
        {"start_date": "2099-08-17", "end_date": "2099-08-16"},
        {"start_date": "bad"},
        {"end_date": "bad"},
        {"end_date": "9999-12-31"},
    ])
    def test_invalid_date_range(self, super_client, dates):
        response = super_client.get("/analysis/data", query_string=dates)
        assert response.status_code == 400
        assert response.get_json()["error"]
