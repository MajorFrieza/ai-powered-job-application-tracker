// The eye button in password fields: shows or hides what was typed.
(() => {
    const setVisible = (button, visible) => {
        document.getElementById(button.getAttribute('aria-controls')).type = visible ? 'text' : 'password';
        button.setAttribute('aria-pressed', String(visible));
        button.title = visible ? 'Hide password' : 'Show password';
    };
    for (const button of document.querySelectorAll('[data-password-toggle]')) {
        button.hidden = false;
        setVisible(button, false);
        button.addEventListener('click', () => setVisible(button, button.getAttribute('aria-pressed') !== 'true'));
        // Hide it again before sending, so the browser never remembers it as ordinary text.
        button.closest('form').addEventListener('submit', () => setVisible(button, false));
    }
})();
