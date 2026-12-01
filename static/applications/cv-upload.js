// Drag a CV file onto the drop area (or choose one) and send it to be read into the text box.
(() => {
    const form = document.querySelector('[data-cv-upload]');
    if (!form) return;
    const input = form.querySelector('[data-cv-file]');
    const zone = form.querySelector('[data-cv-dropzone]');

    const send = () => {
        if (!input.files.length) return;
        zone.classList.add('is-busy');
        zone.querySelector('strong').textContent = `Reading ${input.files[0].name}…`;
        form.requestSubmit();
    };

    input.addEventListener('change', send);
    for (const type of ['dragenter', 'dragover']) {
        zone.addEventListener(type, (event) => {
            event.preventDefault();
            zone.classList.add('is-dragging');
        });
    }
    for (const type of ['dragleave', 'drop']) {
        zone.addEventListener(type, (event) => {
            event.preventDefault();
            zone.classList.remove('is-dragging');
        });
    }
    zone.addEventListener('drop', (event) => {
        if (!event.dataTransfer.files.length) return;
        input.files = event.dataTransfer.files;
        send();
    });
})();
