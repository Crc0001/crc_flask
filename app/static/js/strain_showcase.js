document.addEventListener('click', function (event) {
    const button = event.target.closest('[data-culture-image]');
    if (!button) return;
    const record = button.closest('.culture-record');
    if (!record) return;
    const preview = record.querySelector('.culture-main-preview');
    const link = record.querySelector('.culture-main-link');
    const caption = record.querySelector('.culture-main-caption');
    preview.src = button.dataset.preview;
    preview.alt = button.dataset.label + '代表图';
    link.href = button.dataset.original;
    caption.textContent = button.dataset.label + ' 代表图';
    record.querySelectorAll('[data-culture-image]').forEach(function (item) {
        item.setAttribute('aria-pressed', item === button ? 'true' : 'false');
    });
});

document.addEventListener('click', async function (event) {
    const button = event.target.closest('[data-batch-sequence-id]');
    if (!button) return;
    const sequence = document.getElementById(button.dataset.batchSequenceId);
    if (!sequence) return;
    try {
        await navigator.clipboard.writeText(sequence.textContent.trim());
        button.textContent = '已复制';
        window.setTimeout(function () { button.textContent = '复制序列'; }, 1600);
    } catch (error) {
        button.textContent = '请选中序列复制';
    }
});

function selectKnowledgeBatch(root, selected, remember) {
    if (!['legacy', 'research'].includes(selected)) return;
    const target = root.querySelector('[data-batch-panel="' + selected + '"]');
    if (!target) return;
    root.querySelectorAll('[data-batch-tab]').forEach(function (button) {
        const active = button.dataset.batchTab === selected;
        button.setAttribute('aria-selected', active ? 'true' : 'false');
        button.tabIndex = active ? 0 : -1;
    });
    root.querySelectorAll('[data-batch-panel]').forEach(function (panel) {
        panel.hidden = panel.dataset.batchPanel !== selected;
    });
    if (remember) {
        try { localStorage.setItem('knowledge-batch-tab:' + root.dataset.recordKey, selected); } catch (error) { /* Storage can be disabled by browser policy. */ }
        const url = new URL(window.location.href);
        url.searchParams.set('view', selected);
        url.searchParams.delete('batch');
        url.hash = 'local-evidence';
        window.history.replaceState(null, '', url);
    }
}

document.querySelectorAll('[data-batch-switch]').forEach(function (root) {
    if (!root.querySelector('[data-batch-tab]')) return;
    let selected = root.dataset.forceBatchTab;
    if (!selected) {
        try { selected = localStorage.getItem('knowledge-batch-tab:' + root.dataset.recordKey); } catch (error) { /* Keep the server default. */ }
    }
    if (selected) selectKnowledgeBatch(root, selected, false);
});

document.addEventListener('click', function (event) {
    const button = event.target.closest('[data-batch-tab]');
    if (button) selectKnowledgeBatch(button.closest('[data-batch-switch]'), button.dataset.batchTab, true);
});

document.addEventListener('keydown', function (event) {
    const button = event.target.closest('[data-batch-tab]');
    if (!button || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    const buttons = Array.from(button.closest('[data-batch-switch]').querySelectorAll('[data-batch-tab]'));
    let index = buttons.indexOf(button);
    if (event.key === 'Home') index = 0;
    else if (event.key === 'End') index = buttons.length - 1;
    else index = (index + (event.key === 'ArrowRight' ? 1 : -1) + buttons.length) % buttons.length;
    event.preventDefault();
    buttons[index].click();
    buttons[index].focus();
});
