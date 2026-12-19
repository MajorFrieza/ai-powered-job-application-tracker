// Light and dark mode. Loaded in <head> without defer, so the saved choice is applied before
// the page is drawn and the wrong colours never flash. Dark is the default.
(() => {
    const root = document.documentElement;
    const read = () => { try { return localStorage.getItem('folio-theme'); } catch { return null; } };
    const save = (theme) => { try { localStorage.setItem('folio-theme', theme); } catch { /* Storage is blocked: the choice lasts for this page only. */ } };

    const apply = (theme) => {
        root.dataset.bsTheme = theme;
        const label = theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode';
        for (const button of document.querySelectorAll('[data-theme-toggle]')) {
            button.setAttribute('aria-label', label);
            button.title = label;
        }
    };
    const saved = () => (read() === 'light' ? 'light' : 'dark');

    apply(saved());
    document.addEventListener('DOMContentLoaded', () => apply(root.dataset.bsTheme));
    document.addEventListener('click', (event) => {
        if (!event.target.closest('[data-theme-toggle]')) return;
        const theme = root.dataset.bsTheme === 'dark' ? 'light' : 'dark';
        save(theme);
        apply(theme);
    });
})();
