(function () {
    'use strict';
    var sidebar = document.getElementById('app-navigation');
    var toggle = document.querySelector('[data-nav-toggle]');
    var close = document.querySelector('[data-nav-close]');
    var backdrop = document.querySelector('[data-nav-backdrop]');
    var main = document.querySelector('.app-main');
    var skipLink = document.querySelector('.skip-link');
    var desktop = window.matchMedia('(min-width: 851px)');
    var navigationOpen = false;
    function setNavigation(open, restoreFocus) {
        if (!sidebar || !toggle || !backdrop) return;
        open = Boolean(open && !desktop.matches);
        navigationOpen = open;
        sidebar.classList.toggle('is-open', open);
        toggle.setAttribute('aria-expanded', String(open));
        backdrop.hidden = !open;
        document.body.dataset.navOpen = String(open);
        if (main) main.inert = open;
        if (skipLink) skipLink.inert = open;
        sidebar.inert = !open && !desktop.matches;
        if (open) {
            sidebar.setAttribute('role', 'dialog');
            sidebar.setAttribute('aria-modal', 'true');
        } else {
            sidebar.removeAttribute('role');
            sidebar.removeAttribute('aria-modal');
        }
        if (!open && !desktop.matches) sidebar.setAttribute('aria-hidden', 'true');
        else sidebar.removeAttribute('aria-hidden');
        if (open && close) close.focus();
        else if (restoreFocus && !desktop.matches) toggle.focus();
        else if (desktop.matches && document.activeElement === close) {
            var currentLink = sidebar.querySelector('a[aria-current="page"]') || sidebar.querySelector('a[href]');
            if (currentLink) currentLink.focus();
        }
    }
    if (toggle) toggle.addEventListener('click', function () { setNavigation(!navigationOpen, true); });
    if (close) close.addEventListener('click', function () { setNavigation(false, true); });
    if (backdrop) backdrop.addEventListener('click', function () { setNavigation(false, true); });
    if (sidebar) sidebar.addEventListener('click', function (event) {
        if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        if (event.target.closest('a[href]')) setNavigation(false, false);
    });
    document.addEventListener('keydown', function (event) {
        if (!navigationOpen) return;
        if (event.key === 'Tab') {
            var controls = Array.from(sidebar.querySelectorAll('a[href], button:not([disabled])'))
                .filter(function (control) { return control.getClientRects().length; });
            var first = controls[0];
            var last = controls[controls.length - 1];
            if (!first) { event.preventDefault(); return; }
            if (controls.indexOf(document.activeElement) === -1) {
                event.preventDefault(); (event.shiftKey ? last : first).focus();
            } else if (event.shiftKey && document.activeElement === first) {
                event.preventDefault(); last.focus();
            } else if (!event.shiftKey && document.activeElement === last) {
                event.preventDefault(); first.focus();
            }
        }
        if (event.key === 'Escape') {
            event.preventDefault();
            event.stopPropagation();
            setNavigation(false, true);
        }
    });
    function resetNavigation() {
        setNavigation(false, sidebar && sidebar.contains(document.activeElement));
    }
    if (desktop.addEventListener) desktop.addEventListener('change', resetNavigation);
    else desktop.addListener(resetNavigation);
    window.addEventListener('pagehide', function () { setNavigation(false, false); });
    window.addEventListener('pageshow', resetNavigation);
    setNavigation(false, false);

    var status = document.getElementById('svc-status');
    if (!status) return;
    var healthTimer = null;
    var healthPending = false;
    var healthQueued = false;
    var healthController = null;
    var pageActive = true;
    function clearHealthTimer() {
        if (healthTimer !== null) { window.clearTimeout(healthTimer); healthTimer = null; }
    }
    function renderStatus(state, message, detail) {
        status.className = 'svc-status ' + state;
        var text = status.querySelector('.svc-text');
        if (text && text.textContent !== message) text.textContent = message;
        status.title = detail + ' · ' + new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    }
    function checkHealth() {
        clearHealthTimer();
        if (!pageActive || document.hidden) return;
        if (healthPending) { healthQueued = true; return; }
        healthPending = true;
        healthQueued = false;
        var controller = window.AbortController ? new window.AbortController() : null;
        healthController = controller;
        var timeoutId;
        var timedOut = false;
        var deadline = new Promise(function (resolve, reject) {
            timeoutId = window.setTimeout(function () {
                timedOut = true;
                if (controller) controller.abort();
                reject(new Error('health check timeout'));
            }, 10000);
        });
        var options = { cache: 'no-store' };
        if (controller) options.signal = controller.signal;
        Promise.race([fetch('/healthz', options), deadline]).then(function (response) {
            if (!response.ok || response.redirected) throw new Error('health check failed');
            return response.json();
        }).then(function (data) {
            if (!pageActive || document.hidden) return;
            if (!data || data.success !== true || ['vendor', 'client'].indexOf(data.role) === -1
                    || ['ok', 'degraded'].indexOf(data.status) === -1) throw new Error('invalid health response');
            if (data.status === 'ok') {
                renderStatus('ok', data.role === 'client' ? '远程服务已连接' : '本机服务已连接',
                    '连接检查通过；实际识别状态以检测结果为准' + (data.version ? ' · 版本 ' + data.version : ''));
            } else {
                renderStatus('err', '远程服务未连接', typeof data.upstream_message === 'string' && data.upstream_message
                    ? data.upstream_message : '服务连接暂不可用，将自动重新检查');
            }
        }).catch(function () {
            if (!pageActive || document.hidden) return;
            renderStatus('err', timedOut ? '连接检查超时' : '连接状态待确认', '暂时无法确认连接状态，将自动重新检查');
        }).finally(function () {
            window.clearTimeout(timeoutId);
            healthPending = false;
            healthController = null;
            if (!pageActive || document.hidden) return;
            if (healthQueued) { healthQueued = false; checkHealth(); }
            else healthTimer = window.setTimeout(checkHealth, 60000);
        });
    }
    function stopHealthCheck() {
        clearHealthTimer();
        healthQueued = false;
        if (healthController) healthController.abort();
    }
    document.addEventListener('visibilitychange', function () {
        if (document.hidden) stopHealthCheck();
        else checkHealth();
    });
    window.addEventListener('pagehide', function () { pageActive = false; stopHealthCheck(); });
    window.addEventListener('pageshow', function (event) { pageActive = true; if (event.persisted) checkHealth(); });
    window.addEventListener('online', checkHealth);
    checkHealth();
})();
