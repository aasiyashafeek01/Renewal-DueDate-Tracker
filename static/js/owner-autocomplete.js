document.addEventListener('DOMContentLoaded', () => {
    const wrapper = document.querySelector('.owner-autocomplete');
    if (!wrapper) return;

    const input = wrapper.querySelector('.owner-autocomplete-input');
    const select = wrapper.querySelector('.owner-autocomplete-select');
    const suggestions = wrapper.querySelector('.owner-suggestions');
    const emailInput = document.querySelector('#owner-email-display');

    const searchUrl = wrapper.dataset.searchUrl;

    if (!input || !select || !suggestions || !searchUrl) return;

    let debounceTimer;
    let requestController;
    let activeIndex = -1;
    let currentOwners = [];

    function closeSuggestions() {
        suggestions.hidden = true;
        suggestions.replaceChildren();
        input.setAttribute('aria-expanded', 'false');
        input.removeAttribute('aria-activedescendant');
        activeIndex = -1;
        currentOwners = [];
    }

    function clearSelection() {
        select.value = '';
        if (emailInput) emailInput.value = '';
    }

    function selectOwner(owner) {
        const id = String(owner.id);

        let option = Array.from(select.options).find(
            item => item.value === id
        );

        if (!option) {
            option = new Option(owner.name, id);
            select.add(option);
        }

        select.value = id;
        input.value = owner.name;

        if (emailInput) {
            emailInput.value = owner.email;
        }

        closeSuggestions();
    }

    function highlightOption(index) {
        const options = suggestions.querySelectorAll('[role="option"]');

        if (!options.length) return;

        activeIndex = Math.max(
            0,
            Math.min(index, options.length - 1)
        );

        options.forEach((option, i) => {
            const active = i === activeIndex;
            option.setAttribute('aria-selected', String(active));

            if (active) {
                input.setAttribute(
                    'aria-activedescendant',
                    option.id
                );
                option.scrollIntoView({ block: 'nearest' });
            }
        });
    }

    function showResults(owners) {
        suggestions.replaceChildren();
        currentOwners = owners;
        activeIndex = -1;

        if (!owners.length) {
            const empty = document.createElement('div');
            empty.className = 'owner-suggestion-empty';
            empty.textContent = 'No matching owners found.';
            suggestions.appendChild(empty);
            suggestions.hidden = false;
            input.setAttribute('aria-expanded', 'true');
            return;
        }

        owners.forEach((owner, index) => {
            const option = document.createElement('div');

            option.id = `owner-option-${index}`;
            option.className = 'owner-suggestion';
            option.setAttribute('role', 'option');
            option.setAttribute('aria-selected', 'false');
            option.tabIndex = -1;

            const name = document.createElement('strong');
            name.textContent = owner.name;

            const email = document.createElement('small');
            email.textContent = owner.email;

            const reference = document.createElement('small');
            reference.textContent = owner.owner_ref;

            option.append(name, email, reference);

            option.addEventListener('mousedown', event => {
                event.preventDefault();
                selectOwner(owner);
            });

            suggestions.appendChild(option);
        });

        suggestions.hidden = false;
        input.setAttribute('aria-expanded', 'true');
    }

    async function searchOwners(query) {
        if (requestController) requestController.abort();

        requestController = new AbortController();

        try {
            const url = new URL(searchUrl, window.location.origin);
            url.searchParams.set('q', query);

            const response = await fetch(url, {
                signal: requestController.signal
            });

            if (!response.ok) throw new Error('Owner search failed');

            const data = await response.json();
            showResults(data.results || []);

        } catch (error) {
            if (error.name !== 'AbortError') {
                closeSuggestions();
                console.error(error);
            }
        }
    }

    input.addEventListener('input', () => {
        clearSelection();
        clearTimeout(debounceTimer);

        if (requestController) requestController.abort();

        const query = input.value.trim();

        if (query.length < 2) {
            closeSuggestions();
            return;
        }

        debounceTimer = setTimeout(
            () => searchOwners(query),
            300
        );
    });

    input.addEventListener('keydown', event => {
        if (event.key === 'ArrowDown' && !suggestions.hidden) {
            event.preventDefault();
            highlightOption(activeIndex + 1);
        }

        if (event.key === 'ArrowUp' && !suggestions.hidden) {
            event.preventDefault();
            highlightOption(activeIndex <= 0 ? 0 : activeIndex - 1);
        }

        if (event.key === 'Enter' && !suggestions.hidden) {
            event.preventDefault();

            if (activeIndex >= 0) {
                selectOwner(currentOwners[activeIndex]);
            }
        }

        if (event.key === 'Escape') {
            closeSuggestions();
        }
    });

    // Restore selected Owner details when editing an item.
    if (select.value) {
        const selectedOption = select.options[select.selectedIndex];
        input.value = selectedOption.text;

        // Existing selected option may contain only the Owner name.
        // Email is populated from the Owner search endpoint below.
        searchOwners(selectedOption.text);
    }

    wrapper.closest('form')?.addEventListener('submit', event => {
        if (input.value.trim() && !select.value) {
            event.preventDefault();
            input.setCustomValidity(
                'Please select an Owner from the suggestions.'
            );
            input.reportValidity();
        } else {
            input.setCustomValidity('');
        }
    });

    document.addEventListener('click', event => {
        if (!wrapper.contains(event.target)) {
            closeSuggestions();
        }
    });
});