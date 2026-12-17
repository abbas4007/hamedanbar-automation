// HMB_ORG_MEMBER_APPOINTMENT_SEARCH_V1
(function () {
    "use strict";

    function initMemberSearch(root) {
        const queryInput = root.querySelector("[data-member-search-query]");
        const hiddenInput = root.querySelector("[data-member-search-value]");
        const resultsBox = root.querySelector("[data-member-search-results]");
        const status = root.querySelector("[data-member-search-status]");
        const clearButton = root.querySelector("[data-member-search-clear]");
        const association = document.getElementById("id_association");
        if (!queryInput || !hiddenInput || !resultsBox) return;

        let timer = null;
        let controller = null;
        let requestNumber = 0;

        function closeResults() {
            resultsBox.hidden = true;
            resultsBox.replaceChildren();
        }

        function setStatus(message) {
            if (status) status.textContent = message || "";
        }

        function clearSelection(keepQuery) {
            hiddenInput.value = "";
            delete hiddenInput.dataset.memberType;
            hiddenInput.dispatchEvent(new Event("change", {bubbles: true}));
            if (!keepQuery) queryInput.value = "";
        }

        function choose(item) {
            hiddenInput.value = String(item.id);
            queryInput.value = item.display;
            queryInput.dataset.selectedLabel = item.display;
            hiddenInput.dataset.memberType = item.member_type || "";
            hiddenInput.dispatchEvent(new Event("change", {bubbles: true}));
            closeResults();
            setStatus("انتخاب شد: " + item.display);
        }

        function renderResults(items) {
            resultsBox.replaceChildren();
            if (!items.length) {
                const empty = document.createElement("div");
                empty.className = "list-group-item text-secondary small";
                empty.textContent = "عضو فعالی با این مشخصات پیدا نشد.";
                resultsBox.appendChild(empty);
                resultsBox.hidden = false;
                return;
            }
            items.forEach((item) => {
                const button = document.createElement("button");
                button.type = "button";
                button.className = "list-group-item list-group-item-action text-start";
                button.setAttribute("role", "option");
                const title = document.createElement("span");
                title.className = "d-block fw-semibold";
                title.textContent = item.label;
                button.appendChild(title);
                if (item.detail) {
                    const detail = document.createElement("small");
                    detail.className = "d-block text-secondary mt-1";
                    detail.textContent = item.detail;
                    button.appendChild(detail);
                }
                button.addEventListener("click", () => choose(item));
                resultsBox.appendChild(button);
            });
            resultsBox.hidden = false;
        }

        async function search() {
            const query = queryInput.value.trim();
            const associationId = association ? association.value : "";
            if (hiddenInput.value && query === queryInput.dataset.selectedLabel) return;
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
                setStatus(payload.message || ((payload.results || []).length ? "نتایج جست‌وجو" : "نتیجه‌ای پیدا نشد."));
            } catch (error) {
                if (error.name === "AbortError") return;
                closeResults();
                setStatus("خطا در جست‌وجوی اعضا؛ دوباره تلاش کنید.");
            }
        }

        queryInput.addEventListener("input", () => {
            if (hiddenInput.value) clearSelection(true);
            queryInput.dataset.selectedLabel = "";
            window.clearTimeout(timer);
            timer = window.setTimeout(search, 250);
        });
        queryInput.addEventListener("focus", () => {
            if (queryInput.value.trim().length >= 2 && !hiddenInput.value) search();
        });
        queryInput.addEventListener("keydown", (event) => {
            if (event.key === "Escape") closeResults();
        });
        if (clearButton) {
            clearButton.addEventListener("click", () => {
                clearSelection(false);
                queryInput.dataset.selectedLabel = "";
                closeResults();
                setStatus("انتخاب پاک شد.");
                queryInput.focus();
            });
        }
        if (association) {
            association.addEventListener("change", () => {
                clearSelection(false);
                queryInput.dataset.selectedLabel = "";
                closeResults();
                setStatus("برای کانون انتخاب‌شده عضو را جست‌وجو کنید.");
            });
        }
        document.addEventListener("click", (event) => {
            if (!root.contains(event.target)) closeResults();
        });

        if (hiddenInput.value && queryInput.value) {
            queryInput.dataset.selectedLabel = queryInput.value;
        }
    }

    function init() {
        document.querySelectorAll("[data-member-search]").forEach(initMemberSearch);
    }
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
    else init();
})();
