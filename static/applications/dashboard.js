(() => {
    for (const bar of document.querySelectorAll('.progress-value[data-width]')) {
        const width = Number(bar.dataset.width);
        if (Number.isFinite(width)) bar.style.width = `${Math.max(0, Math.min(100, width))}%`;
    }
})();
