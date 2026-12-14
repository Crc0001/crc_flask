/* Optional, locally bundled Motion transitions. Content is visible without it. */
(function () {
    'use strict';
    const preference = window.matchMedia('(prefers-reduced-motion: reduce)');
    const active = new Map();

    function restore(element, styles) {
        Object.keys(styles).forEach(function (property) {
            if (styles[property]) element.style.setProperty(property, styles[property]);
            else element.style.removeProperty(property);
        });
    }

    function cancel(element) {
        const record = active.get(element);
        if (!record) return;
        active.delete(element);
        try { record.control.cancel(); } catch (error) {
            // A presentation-only failure must not interrupt the page interaction.
        } finally { restore(element, record.styles); }
    }

    function cancelAll() {
        Array.from(active.keys()).forEach(cancel);
    }

    function enter(element, preset) {
        if (!element) return;
        cancel(element);
        if (element.hidden || document.hidden || preference.matches || !window.Motion
                || typeof window.Motion.animate !== 'function') return;
        const styles = {
            opacity: element.style.getPropertyValue('opacity'),
            transform: element.style.getPropertyValue('transform')
        };
        try {
            const introduction = preset === 'intro';
            const control = window.Motion.animate(element, {
                opacity: [0, 1],
                transform: ['translateY(' + (introduction ? 12 : 7) + 'px)', 'translateY(0px)']
            }, {
                duration: introduction ? 0.42 : 0.24,
                ease: [0.22, 1, 0.36, 1]
            });
            active.set(element, { control: control, styles: styles });
            const finish = function () {
                if (active.get(element) && active.get(element).control === control) cancel(element);
            };
            control.then(finish, finish);
        } catch (error) {
            active.delete(element);
            restore(element, styles);
        }
    }

    window.WorkspaceMotion = { enter: enter, cancel: cancel, cancelAll: cancelAll };
    if (preference.addEventListener) preference.addEventListener('change', cancelAll);
    else preference.addListener(cancelAll);
    document.addEventListener('visibilitychange', function () { if (document.hidden) cancelAll(); });
    window.addEventListener('pagehide', cancelAll);
})();
