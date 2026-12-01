(() => {
    const FIELD_LABELS = {
        company: 'company',
        company_website: 'company website',
        role: 'role',
        location: 'location',
        job_type: 'job type',
        deadline_date: 'application deadline',
        job_description: 'job description',
    };
    const SOURCE_LABELS = {
        structured_data: 'the job data published on the page',
        page_text: 'the page text (read by AI and checked against the page)',
        pasted_text: 'your pasted text (read by AI and checked against the text)',
    };

    const listText = (items) => {
        if (items.length <= 1) return items.join('');
        return `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`;
    };

    const setUp = (widget) => {
        const form = widget.closest('form');
        if (!form) return;
        const endpoint = widget.dataset.endpoint;
        const linkInput = widget.querySelector('[data-autofill-link]');
        const linkButton = widget.querySelector('[data-autofill-submit]');
        const toggle = widget.querySelector('[data-autofill-toggle]');
        const pasteBox = widget.querySelector('.autofill-paste');
        const textInput = widget.querySelector('[data-autofill-text]');
        const textButton = widget.querySelector('[data-autofill-text-submit]');
        const status = widget.querySelector('[data-autofill-status]');
        const csrfToken = form.querySelector('[name=csrfmiddlewaretoken]')?.value || '';

        const showStatus = (message, isError = false) => {
            status.textContent = message;
            status.classList.toggle('is-error', isError);
        };

        const openPaste = () => {
            pasteBox.hidden = false;
            toggle.setAttribute('aria-expanded', 'true');
        };

        const clearMarks = () => {
            for (const note of form.querySelectorAll('.autofill-mark')) note.remove();
        };

        const markField = (field) => {
            const note = document.createElement('div');
            note.className = 'autofill-mark';
            note.textContent = 'Autofilled from the posting';
            field.after(note);
            const remove = () => note.remove();
            field.addEventListener('input', remove, { once: true });
            field.addEventListener('change', remove, { once: true });
        };

        const run = async (body, button) => {
            showStatus(body.job_link ? 'Reading the posting…' : 'Reading the text…');
            linkButton.disabled = true;
            textButton.disabled = true;
            button.setAttribute('aria-busy', 'true');
            try {
                const response = await fetch(endpoint, {
                    method: 'POST',
                    headers: {
                        Accept: 'application/json',
                        'Content-Type': 'application/json',
                        'X-CSRFToken': csrfToken,
                    },
                    body: JSON.stringify(body),
                });
                let data = {};
                try {
                    data = await response.json();
                } catch {
                    // Leave data empty; a generic message is shown below.
                }
                if (!response.ok) {
                    if (data.suggest_paste) openPaste();
                    const detail = data.detail || Object.values(data).flat().join(' ');
                    throw new Error(detail || `Autofill failed (HTTP ${response.status}).`);
                }

                clearMarks();
                const filled = [];
                for (const [name, value] of Object.entries(data.fields || {})) {
                    const field = form.elements.namedItem(name);
                    if (!field || !value) continue;
                    field.value = value;
                    if (FIELD_LABELS[name]) {
                        markField(field);
                        filled.push(FIELD_LABELS[name]);
                    }
                }
                const missing = data.missing || [];
                let message = filled.length
                    ? `Filled ${listText(filled)} from ${SOURCE_LABELS[data.source] || 'the posting'}.`
                    : 'Nothing could be filled.';
                if (missing.length) message += ` Not found: ${listText(missing)}. Fill these in yourself if needed.`;
                showStatus(`${message} Review everything before saving.`);
            } catch (error) {
                showStatus(error.message, true);
            } finally {
                linkButton.disabled = false;
                textButton.disabled = false;
                button.removeAttribute('aria-busy');
            }
        };

        const submitLink = () => {
            const url = linkInput.value.trim();
            if (!url) {
                showStatus('Paste a job link first.', true);
                linkInput.focus();
                return;
            }
            if (!linkInput.checkValidity()) {
                showStatus('That does not look like a full link. It should start with https://', true);
                linkInput.focus();
                return;
            }
            run({ job_link: url }, linkButton);
        };

        linkButton.addEventListener('click', submitLink);
        // Enter in the link box should autofill, not submit the whole application form.
        linkInput.addEventListener('keydown', (event) => {
            if (event.key === 'Enter') {
                event.preventDefault();
                submitLink();
            }
        });
        toggle.addEventListener('click', () => {
            const opening = pasteBox.hidden;
            pasteBox.hidden = !opening;
            toggle.setAttribute('aria-expanded', String(opening));
            if (opening) textInput.focus();
        });
        textButton.addEventListener('click', () => {
            const text = textInput.value.trim();
            if (!text) {
                showStatus('Paste the job posting text first.', true);
                textInput.focus();
                return;
            }
            run({ job_text: text }, textButton);
        });
    };

    for (const widget of document.querySelectorAll('[data-autofill]')) setUp(widget);
})();
