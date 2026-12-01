(() => {
    const form = document.querySelector('#cv-match-form');
    const result = document.querySelector('#cv-match-result');
    const errorBox = document.querySelector('#cv-match-error');
    if (!form || !result || !errorBox) return;

    const button = form.querySelector('button[type=submit]');
    const csrfToken = form.querySelector('[name=csrfmiddlewaretoken]').value;

    const add = (parent, tag, text, className) => {
        const element = document.createElement(tag);
        if (className) element.className = className;
        if (text !== undefined) element.textContent = text;
        parent.append(element);
        return element;
    };

    const render = (match) => {
        const box = document.createElement('div');
        box.className = 'analysis-result';
        add(box, 'h3', 'Fit');
        add(box, 'p', match.fit_summary);

        add(box, 'h3', 'Shown in your CV');
        if (match.matched.length) {
            const list = add(box, 'ul', undefined, 'cv-evidence');
            for (const item of match.matched) {
                const entry = add(list, 'li');
                add(entry, 'strong', item.requirement);
                add(entry, 'q', item.evidence);
            }
        } else {
            add(box, 'p', 'None of the job’s requirements could be matched to a line in your CV.');
        }

        add(box, 'h3', 'Not shown in your CV');
        if (match.missing.length) {
            const list = add(box, 'ul');
            for (const item of match.missing) add(list, 'li', item);
        } else {
            add(box, 'p', 'No important gaps found.');
        }

        const when = match.matched_at
            ? new Date(match.matched_at).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
            : '';
        const dropped = match.dropped
            ? ` ${match.dropped} unsupported claim${match.dropped === 1 ? '' : 's'} removed.`
            : '';
        add(
            box,
            'p',
            `AI-generated${match.model ? ` by ${match.model}` : ''}${when ? ` on ${when}` : ''}. `
                + `Every “shown in your CV” item is checked against a quote from your CV.${dropped}`,
            'analysis-attribution mb-0',
        );
        result.replaceChildren(box);
    };

    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        errorBox.textContent = '';
        button.disabled = true;
        const label = button.textContent;
        button.textContent = 'Comparing…';
        try {
            const response = await fetch(form.dataset.endpoint, {
                method: 'POST',
                headers: { Accept: 'application/json', 'X-CSRFToken': csrfToken },
            });
            let data = {};
            try {
                data = await response.json();
            } catch {
                // A generic message is shown below.
            }
            if (!response.ok) throw new Error(data.detail || `Comparison failed (HTTP ${response.status}).`);
            render(data.cv_match);
            button.textContent = 'Compare again';
            return;
        } catch (error) {
            errorBox.textContent = error.message;
            button.textContent = label;
        } finally {
            button.disabled = false;
        }
    });
})();
