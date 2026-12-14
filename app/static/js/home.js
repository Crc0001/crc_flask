(function () {
    'use strict';
    const root = document.querySelector('[data-home]');
    if (!root) return;
    const panels = Array.from(root.querySelectorAll('[data-home-slide-panel]'));
    const slideButtons = Array.from(root.querySelectorAll('[data-home-slide]'));
    const player = root.querySelector('[data-home-play]');
    const hero = root.querySelector('[data-home-hero]');
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
    const tags = [['图像 · 发现', '知识 · 连接'], ['公共 · 参考', '本地 · 积累'], ['实验 · 观察', '结果 · 归档']];
    let currentSlide = 0;
    let requestedPlayback = true;
    let timer = null;
    function renderSlide(index) {
        if (window.WorkspaceMotion) panels.forEach(window.WorkspaceMotion.cancel);
        currentSlide = (index + panels.length) % panels.length;
        panels.forEach(function (panel, position) {
            const inactive = position !== currentSlide;
            panel.hidden = inactive;
            panel.inert = inactive;
            panel.setAttribute('aria-hidden', String(inactive));
        });
        slideButtons.forEach(function (button, position) { button.setAttribute('aria-pressed', String(position === currentSlide)); });
        root.querySelector('[data-home-slide-count]').textContent = '0' + (currentSlide + 1) + ' / 03';
        root.querySelector('[data-home-image-tag]').textContent = tags[currentSlide][0];
        root.querySelector('[data-home-knowledge-tag]').textContent = tags[currentSlide][1];
        root.dataset.homeScene = String(currentSlide);
        if (window.WorkspaceMotion) window.WorkspaceMotion.enter(panels[currentSlide], 'intro');
    }
    function syncPlayback() {
        if (timer !== null) { window.clearInterval(timer); timer = null; }
        const enabled = requestedPlayback && !motion.matches;
        const playing = enabled && !document.hidden;
        root.classList.toggle('home-is-playing', playing);
        player.setAttribute('aria-pressed', String(enabled));
        player.disabled = motion.matches;
        root.querySelector('[data-home-play-icon]').hidden = enabled;
        root.querySelector('[data-home-pause-icon]').hidden = !enabled;
        root.querySelector('[data-home-play-label]').textContent = motion.matches ? '静态介绍' : (enabled ? '暂停介绍' : '播放介绍');
        player.title = motion.matches ? '已遵循系统的减少动态效果设置，可手动切换介绍' : '';
        if (playing) timer = window.setInterval(function () { renderSlide(currentSlide + 1); }, 6500);
    }
    slideButtons.forEach(function (button, position) {
        button.addEventListener('click', function () { requestedPlayback = false; renderSlide(position); syncPlayback(); });
        button.addEventListener('keydown', function (event) {
            if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
            event.preventDefault();
            const next = event.key === 'Home' ? 0 : event.key === 'End' ? panels.length - 1 :
                (position + (event.key === 'ArrowRight' ? 1 : -1) + panels.length) % panels.length;
            requestedPlayback = false;
            slideButtons[next].focus(); renderSlide(next); syncPlayback();
        });
    });
    if (hero) hero.addEventListener('focusin', function (event) {
        if (!player.contains(event.target)) { requestedPlayback = false; syncPlayback(); }
    });
    player.addEventListener('click', function () { requestedPlayback = !requestedPlayback; syncPlayback(); });
    document.addEventListener('visibilitychange', syncPlayback);
    if (motion.addEventListener) motion.addEventListener('change', syncPlayback);
    else motion.addListener(syncPlayback);
    window.addEventListener('pagehide', function () { if (timer !== null) window.clearInterval(timer); });
    window.addEventListener('pageshow', syncPlayback);
    const feedTabs = Array.from(root.querySelectorAll('[data-home-feed]'));
    function selectFeed(button, focus) {
        feedTabs.forEach(function (tab) {
            const active = tab === button;
            tab.setAttribute('aria-selected', String(active)); tab.tabIndex = active ? 0 : -1;
            const panel = root.querySelector('#' + tab.getAttribute('aria-controls'));
            if (window.WorkspaceMotion) window.WorkspaceMotion.cancel(panel);
            panel.hidden = !active;
            if (active && window.WorkspaceMotion) window.WorkspaceMotion.enter(panel);
        });
        if (focus) button.focus();
    }
    feedTabs.forEach(function (button, position) {
        button.addEventListener('click', function () { selectFeed(button, false); });
        button.addEventListener('keydown', function (event) {
            if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
            event.preventDefault();
            const next = event.key === 'Home' ? 0 : event.key === 'End' ? feedTabs.length - 1 :
                (position + (event.key === 'ArrowRight' ? 1 : -1) + feedTabs.length) % feedTabs.length;
            selectFeed(feedTabs[next], true);
        });
    });
    renderSlide(0); syncPlayback();
})();
