// Search, filter, sort, and the "deadline passed" highlight, shared by the list and the board.
// Rows and cards carry data-status, data-search, data-applied and data-deadline (ISO dates).
(() => {
    const search = document.querySelector('[data-application-search]');
    const filter = document.querySelector('[data-status-filter]');
    const sort = document.querySelector('[data-sort]');
    if (!search && !filter && !sort) return;

    const SORT_KEY = 'folio.sort';
    const DUE_SOON_DAYS = 7;
    // "Today" comes from the server, in the app's time zone, so every page agrees on it.
    const today = document.body.dataset.today || new Date().toISOString().slice(0, 10);

    const addDays = (isoDate, days) => {
        const date = new Date(`${isoDate}T00:00:00Z`);
        date.setUTCDate(date.getUTCDate() + days);
        return date.toISOString().slice(0, 10);
    };
    const dueSoonLimit = addDays(today, DUE_SOON_DAYS);

    // "2026-11-20" -> "20 Nov" (with the year when it is not this year).
    const formatDate = (isoDate) => {
        if (!isoDate) return '';
        const date = new Date(`${isoDate}T00:00:00Z`);
        if (Number.isNaN(date.getTime())) return isoDate;
        const options = { day: 'numeric', month: 'short', timeZone: 'UTC' };
        if (isoDate.slice(0, 4) !== today.slice(0, 4)) options.year = 'numeric';
        return date.toLocaleDateString('en-GB', options);
    };

    // A passed deadline no longer matters once the application has been rejected.
    const isDeadlinePassed = (item) => Boolean(
        item.dataset.deadline && item.dataset.deadline < today && item.dataset.status !== 'Rejected',
    );
    const isDeadlineSoon = (item) => Boolean(
        item.dataset.deadline
        && item.dataset.deadline >= today
        && item.dataset.deadline <= dueSoonLimit
        && item.dataset.status !== 'Rejected',
    );

    const matchesFilter = (item, choice) => {
        if (!choice) return true;
        if (choice === 'deadline-passed') return isDeadlinePassed(item);
        if (choice === 'deadline-soon') return isDeadlineSoon(item);
        return item.dataset.status === choice;
    };

    const byText = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
    const comparators = {
        'applied-desc': (a, b) => byText(b.dataset.applied || '', a.dataset.applied || ''),
        'applied-asc': (a, b) => byText(a.dataset.applied || '', b.dataset.applied || ''),
        // Earliest deadline first, so passed deadlines lead; applications without one go last.
        'deadline-asc': (a, b) => {
            const first = a.dataset.deadline || '9999-12-31';
            const second = b.dataset.deadline || '9999-12-31';
            return byText(first, second) || byText(b.dataset.applied || '', a.dataset.applied || '');
        },
    };

    const showDeadlineState = (item) => {
        const passed = isDeadlinePassed(item);
        item.classList.toggle('is-deadline-passed', passed);
        const label = item.querySelector('.deadline-label');
        if (label) label.hidden = !passed;
        const tag = item.querySelector('[data-deadline-tag]');
        if (tag) {
            tag.classList.toggle('deadline-expired', passed);
            const day = formatDate(item.dataset.deadline);
            tag.textContent = passed ? `Deadline passed · ${day}` : `Due ${day}`;
        }
    };

    const sortChildren = (container, selector, compare) => {
        const items = Array.from(container.children).filter((child) => child.matches(selector));
        items.sort(compare);
        for (const item of items) container.append(item);
    };

    const apply = () => {
        const query = search?.value.trim().toLowerCase() || '';
        const choice = filter?.value || '';
        const rows = Array.from(document.querySelectorAll('[data-application-row]'));
        const cards = Array.from(document.querySelectorAll('.application-card'));

        for (const item of [...rows, ...cards]) {
            showDeadlineState(item);
            item.hidden = !(item.dataset.search || '').includes(query) || !matchesFilter(item, choice);
        }

        const compare = comparators[sort?.value] || comparators['applied-desc'];
        for (const body of new Set(rows.map((row) => row.parentElement))) {
            sortChildren(body, '[data-application-row]', compare);
        }
        for (const column of document.querySelectorAll('[data-cards]')) {
            sortChildren(column, '.application-card', compare);
        }

        const emptyMessage = document.querySelector('[data-filter-empty]');
        if (emptyMessage) emptyMessage.classList.toggle('d-none', rows.some((row) => !row.hidden));
    };

    if (sort) {
        try {
            const saved = window.localStorage.getItem(SORT_KEY);
            if (saved && comparators[saved]) sort.value = saved;
        } catch {
            // Storage can be unavailable (private windows); the default order is fine.
        }
        sort.addEventListener('change', () => {
            try {
                window.localStorage.setItem(SORT_KEY, sort.value);
            } catch {
                // Not remembered this time; nothing else depends on it.
            }
            apply();
        });
    }
    search?.addEventListener('input', apply);
    filter?.addEventListener('change', apply);

    // board.js and status-select.js call this after cards load or an application moves.
    window.folioFilters = { apply, formatDate };
    apply();
})();
