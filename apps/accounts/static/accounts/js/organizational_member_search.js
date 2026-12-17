// HMB_ORG_MEMBER_APPOINTMENT_MULTISELECT_V5
(function () {
    "use strict";

    function initMemberSearch(root) {
        const queryInput = root.querySelector("[data-member-search-query]");
        const primaryInput = root.querySelector("[data-member-search-value]");
        const resultsBox = root.querySelector("[data-member-search-results]");
        const selectedBox = root.querySelector("[data-member-search-selected]");
        const valuesBox = root.querySelector("[data-member-search-multiple-values]");
        const status = root.querySelector("[data-member-search-status]");
        const clearButton = root.querySelector("[data-member-search-clear]");
        const association = document.getElementById("id_association");
        if (!queryInput || !primaryInput || !resultsBox || !selectedBox || !valuesBox) return;

        let timer = null;
        let controller = null;
        let requestNumber = 0;
        const selected = new Map();

        function setStatus(message) {
            const count = selected.size;
            const prefix = count ? count + " عضو انتخاب شده‌اند. " : "";
            if (status) status.textContent = prefix + (message || "");
        }

        function closeResults() {
            resultsBox.hidden = true;
            resultsBox.replaceChildren();
            queryInput.setAttribute("aria-expanded", "false");
        }

        function syncFormValues() {
            const entries = Array.from(selected.values());
            primaryInput.value = entries.length ? String(entries[0].id) : "";
            if (entries.length && entries[0].member_type) {
                primaryInput.dataset.memberType = entries[0].member_type;
            } else {
                delete primaryInput.dataset.memberType;
            }
            primaryInput.dispatchEvent(new Event("change", {bubbles: true}));

            valuesBox.replaceChildren();
            const fieldName = valuesBox.dataset.fieldName;
            entries.forEach((item) => {
                const input = document.createElement("input");
                input.type = "hidden";
                input.name = fieldName;
                input.value = String(item.id);
                input.dataset.memberSearchMultipleValue = "true";
                valuesBox.appendChild(input);
            });
        }

        function renderSelected() {
            selectedBox.replaceChildren();
            selected.forEach((item, id) => {
                const chip = document.createElement("span");
                chip.className = "badge rounded-pill text-bg-light border d-inline-flex align-items-center gap-2 p-2";
                const label = document.createElement("span");
                label.textContent = item.display;
                const remove = document.createElement("button");
                remove.type = "button";
                remove.className = "btn-close";
                remove.setAttribute("aria-label", "حذف " + item.display);
                remove.dataset.memberSearchRemove = String(id);
                chip.append(label, remove);
                selectedBox.appendChild(chip);
            });
            syncFormValues();
            setStatus("برای افزودن عضو بعدی، جست‌وجوی دیگری انجام دهید.");
        }

        function addSelected(item) {
            const id = String(item.id);
            if (selected.has(id)) {
                setStatus("این عضو قبلاً انتخاب شده است.");
                return;
            }
            if (selected.size >= 50) {
                setStatus("در هر نوبت حداکثر ۵۰ نفر را می‌توانید انتخاب کنید.");
                return;
            }
            selected.set(id, {
                id: id,
                display: item.display || item.label || "عضو",
                member_type: item.member_type || ""
            });
            renderSelected();
            queryInput.value = "";
            closeResults();
            queryInput.focus();
        }

        function clearSelection(clearQuery) {
            selected.clear();
            renderSelected();
            if (clearQuery) queryInput.value = "";
        }

        function renderResults(items) {
            resultsBox.replaceChildren();
            if (!items.length) {
                const empty = document.createElement("div");
                empty.className = "list-group-item text-secondary small";
                empty.textContent = "عضو فعالی با این مشخصات پیدا نشد.";
                resultsBox.appendChild(empty);
            } else {
                items.forEach((item) => {
                    const button = document.createElement("button");
                    button.type = "button";
                    button.className = "list-group-item list-group-item-action text-start";
                    button.setAttribute("role", "option");
                    const alreadySelected = selected.has(String(item.id));
                    if (alreadySelected) button.disabled = true;
                    const title = document.createElement("span");
                    title.className = "d-block fw-semibold";
                    title.textContent = alreadySelected ? item.label + " — انتخاب شده" : item.label;
                    button.appendChild(title);
                    if (item.detail) {
                        const detail = document.createElement("small");
                        detail.className = "d-block text-secondary mt-1";
                        detail.textContent = item.detail;
                        button.appendChild(detail);
                    }
                    if (!alreadySelected) button.addEventListener("click", () => addSelected(item));
                    resultsBox.appendChild(button);
                });
            }
            resultsBox.hidden = false;
            queryInput.setAttribute("aria-expanded", "true");
        }

        async function search() {
            const query = queryInput.value.trim();
            const associationId = association ? association.value : "";
            if (query.length < 2) {
                closeResults();
                setStatus("برای جست‌وجو حداقل دو نویسه وارد کنید.");
                return;
            }
            if (!associationId) {
                closeResults();
                setStatus("ابتدا کانون را انتخاب کنید.");
                return;
            }
            if (controller) controller.abort();
            controller = new AbortController();
            const currentRequest = ++requestNumber;
            const params = new URLSearchParams({q: query, association: associationId});
            setStatus("در حال جست‌وجو…");
            try {
                const response = await fetch(root.dataset.searchUrl + "?" + params.toString(), {
                    method: "GET",
                    credentials: "same-origin",
                    headers: {"Accept": "application/json"},
                    signal: controller.signal
                });
                if (!response.ok) throw new Error("search_failed");
                const payload = await response.json();
                if (currentRequest !== requestNumber) return;
                renderResults(payload.results || []);
                setStatus(payload.message || ((payload.results || []).length ? "برای افزودن هر نتیجه کلیک کنید." : "نتیجه‌ای پیدا نشد."));
            } catch (error) {
                if (error.name === "AbortError") return;
                closeResults();
                setStatus("خطا در جست‌وجوی اعضا؛ دوباره تلاش کنید.");
            }
        }

        selectedBox.querySelectorAll("[data-member-search-chip]").forEach((chip) => {
            const id = chip.dataset.memberId;
            const label = chip.querySelector("[data-member-search-chip-label]");
            if (!id || !label) return;
            selected.set(String(id), {
                id: String(id),
                display: label.textContent.trim(),
                member_type: chip.dataset.memberType || ""
            });
        });
        renderSelected();

        queryInput.addEventListener("input", () => {
            window.clearTimeout(timer);
            timer = window.setTimeout(search, 250);
        });
        queryInput.addEventListener("focus", () => {
            if (queryInput.value.trim().length >= 2) search();
        });
        queryInput.addEventListener("keydown", (event) => {
            if (event.key === "Escape") closeResults();
            if (event.key === "Enter") event.preventDefault();
        });
        selectedBox.addEventListener("click", (event) => {
            const remove = event.target.closest("[data-member-search-remove]");
            if (!remove) return;
            selected.delete(String(remove.dataset.memberSearchRemove));
            renderSelected();
        });
        if (clearButton) {
            clearButton.addEventListener("click", () => {
                clearSelection(true);
                closeResults();
                setStatus("همه انتخاب‌ها پاک شدند.");
                queryInput.focus();
            });
        }
        if (association) {
            association.addEventListener("change", () => {
                clearSelection(true);
                closeResults();
                setStatus("برای کانون انتخاب‌شده اعضا را جست‌وجو کنید.");
            });
        }
        document.addEventListener("click", (event) => {
            if (!root.contains(event.target)) closeResults();
        });
    }

    function init() {
        document.querySelectorAll("[data-member-search]").forEach(initMemberSearch);
    }
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
    else init();
})();
