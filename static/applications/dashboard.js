// Set bar heights from data-height (a percentage), without inline styles in the HTML.
(() => {
    for (const bar of document.querySelectorAll('[data-height]')) {
        const height = Number(bar.dataset.height);
        if (Number.isFinite(height)) bar.style.height = `${Math.max(0, Math.min(100, height))}%`;
    }
})();
