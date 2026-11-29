(function () {
    "use strict";

    // Version marker is intentionally not used as a global early-return guard.
    // An older copy of this file may already have set the previous flag before
    // the page receives this corrected copy. Each input is guarded individually.
    window.__secretariatJalaliDatepickerVersion = "2026-11-20-v2";

    const INTAKE_DATE_INPUTS = "form.intake-form input.jalali-date-input";
    const LEGACY_DATE_INPUTS = "input[data-jdp]";
    const MONTH_NAMES = [
        "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
        "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"
    ];
    const WEEK_DAYS = ["شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه"];
    const PERSIAN_DIGITS = "۰۱۲۳۴۵۶۷۸۹";
    const DIGIT_MAP = {
        "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4",
        "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9",
        "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4",
        "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9"
    };
    const MIN_JALALI_YEAR = 1300;
    const MAX_JALALI_YEAR = 1500;
    const DAY_MS = 24 * 60 * 60 * 1000;
    const yearCache = new Map();

    let jalaliFormatter = null;
    let tehranTodayFormatter = null;
    let activePicker = null;

    function normalizeDigits(value) {
        return String(value == null ? "" : value)
            .replace(/[۰-۹٠-٩]/g, function (char) { return DIGIT_MAP[char] || char; })
            .replace(/[\u200e\u200f\u202a\u202c\u00a0]/g, "")
            .trim();
    }

    function toPersianDigits(value) {
        return String(value).replace(/\d/g, function (digit) {
            return PERSIAN_DIGITS[Number(digit)];
        });
    }

    function pad2(value) {
        return String(value).padStart(2, "0");
    }

    function getFormatter() {
        if (!jalaliFormatter) {
            jalaliFormatter = new Intl.DateTimeFormat("en-US-u-ca-persian-nu-latn", {
                timeZone: "UTC",
                year: "numeric",
                month: "numeric",
                day: "numeric"
            });
        }
        return jalaliFormatter;
    }

    function getJalaliParts(date) {
        const parts = getFormatter().formatToParts(date);
        const result = {};
        parts.forEach(function (part) {
            if (part.type === "year" || part.type === "month" || part.type === "day") {
                result[part.type] = Number(normalizeDigits(part.value));
            }
        });
        if (!Number.isFinite(result.year) || !Number.isFinite(result.month) || !Number.isFinite(result.day)) {
            throw new Error("مرورگر نتوانست تاریخ شمسی را محاسبه کند.");
        }
        return result;
    }

    function getTehranJalaliToday() {
        if (!tehranTodayFormatter) {
            tehranTodayFormatter = new Intl.DateTimeFormat("en-US-u-ca-persian-nu-latn", {
                timeZone: "Asia/Tehran",
                year: "numeric",
                month: "numeric",
                day: "numeric"
            });
        }
        const result = {};
        tehranTodayFormatter.formatToParts(new Date()).forEach(function (part) {
            if (part.type === "year" || part.type === "month" || part.type === "day") {
                result[part.type] = Number(normalizeDigits(part.value));
            }
        });
        return result;
    }

    function getJalaliYearMonths(jalaliYear) {
        if (yearCache.has(jalaliYear)) return yearCache.get(jalaliYear);

        // The first day of a Jalali year falls around March 20/21. Find it
        // through the browser's Persian-calendar implementation, then build
        // all twelve month arrays from actual calendar dates.
        const searchStart = Date.UTC(jalaliYear + 621, 2, 15, 12, 0, 0);
        let yearStart = null;
        for (let offset = 0; offset < 16; offset += 1) {
            const timestamp = searchStart + (offset * DAY_MS);
            const parts = getJalaliParts(new Date(timestamp));
            if (parts.year === jalaliYear && parts.month === 1 && parts.day === 1) {
                yearStart = timestamp;
                break;
            }
        }
        if (yearStart === null) {
            throw new Error("شروع سال شمسی در مرورگر پیدا نشد: " + jalaliYear);
        }

        const months = Array.from({ length: 12 }, function () { return []; });
        for (let offset = 0; offset < 370; offset += 1) {
            const timestamp = yearStart + (offset * DAY_MS);
            const date = new Date(timestamp);
            const parts = getJalaliParts(date);
            if (parts.year !== jalaliYear) break;
            if (parts.month >= 1 && parts.month <= 12) {
                months[parts.month - 1].push({
                    day: parts.day,
                    weekday: (date.getUTCDay() + 1) % 7
                });
            }
        }

        if (months.some(function (month) { return month.length === 0; })) {
            throw new Error("ساختار ماه‌های سال شمسی کامل نیست: " + jalaliYear);
        }

        const result = months;
        yearCache.set(jalaliYear, result);
        if (yearCache.size > 8) {
            const oldestKey = yearCache.keys().next().value;
            yearCache.delete(oldestKey);
        }
        return result;
    }

    function parseInputDate(value) {
        const normalized = normalizeDigits(value);
        const match = normalized.match(/^(\d{4})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{1,2})$/);
        if (!match) return null;

        const year = Number(match[1]);
        const month = Number(match[2]);
        const day = Number(match[3]);
        if (year < MIN_JALALI_YEAR || year > MAX_JALALI_YEAR || month < 1 || month > 12 || day < 1) {
            return null;
        }

        const days = getJalaliYearMonths(year)[month - 1];
        if (day > days.length) return null;
        return { year: year, month: month, day: day };
    }

    function createElement(tagName, className, text) {
        const element = document.createElement(tagName);
        if (className) element.className = className;
        if (text !== undefined) element.textContent = text;
        return element;
    }

    function createActionButton(label, action, title, className) {
        const button = createElement("button", className || "sjd-nav-button", label);
        button.type = "button";
        button.dataset.action = action;
        button.title = title;
        button.setAttribute("aria-label", title);
        return button;
    }

    function clampYear(year) {
        return Math.max(MIN_JALALI_YEAR, Math.min(MAX_JALALI_YEAR, year));
    }

    function changeMonth(picker, delta) {
        let nextMonth = picker.state.month + delta;
        let nextYear = picker.state.year;
        if (nextMonth < 1) {
            nextMonth = 12;
            nextYear -= 1;
        } else if (nextMonth > 12) {
            nextMonth = 1;
            nextYear += 1;
        }
        if (nextYear < MIN_JALALI_YEAR || nextYear > MAX_JALALI_YEAR) return;
        picker.state.year = nextYear;
        picker.state.month = nextMonth;
        renderPicker(picker);
    }

    function changeYear(picker, delta) {
        const nextYear = picker.state.year + delta;
        if (nextYear < MIN_JALALI_YEAR || nextYear > MAX_JALALI_YEAR) return;
        picker.state.year = nextYear;
        renderPicker(picker);
    }

    function updatePopupPosition(picker) {
        if (!picker || picker.popup.hidden) return;
        const inputRect = picker.input.getBoundingClientRect();
        const popup = picker.popup;
        popup.style.visibility = "hidden";
        popup.style.left = "0px";
        popup.style.top = "0px";
        const popupRect = popup.getBoundingClientRect();
        const margin = 12;
        let left = inputRect.right - popupRect.width;
        left = Math.max(margin, Math.min(left, window.innerWidth - popupRect.width - margin));

        let top = inputRect.bottom + 8;
        if (top + popupRect.height > window.innerHeight - margin) {
            top = inputRect.top - popupRect.height - 8;
        }
        top = Math.max(margin, Math.min(top, window.innerHeight - popupRect.height - margin));

        popup.style.left = Math.round(left) + "px";
        popup.style.top = Math.round(top) + "px";
        popup.style.visibility = "visible";
    }

    function closePicker(picker) {
        if (!picker) return;
        picker.popup.hidden = true;
        picker.trigger.setAttribute("aria-expanded", "false");
        if (activePicker === picker) activePicker = null;
    }

    function setInputDate(picker, date) {
        const value = date.year + "/" + pad2(date.month) + "/" + pad2(date.day);
        picker.input.value = toPersianDigits(value);
        picker.input.dispatchEvent(new Event("input", { bubbles: true }));
        picker.input.dispatchEvent(new Event("change", { bubbles: true }));
        picker.input.dispatchEvent(new Event("jdp:change", { bubbles: true }));
        closePicker(picker);
    }

    function createSelect(labelText, className, options, selectedValue, onChange) {
        const label = createElement("label", "sjd-select-label");
        label.appendChild(createElement("span", "sjd-visually-hidden", labelText));
        const select = createElement("select", className);
        select.setAttribute("aria-label", labelText);
        options.forEach(function (item) {
            const option = createElement("option", "", item.label);
            option.value = String(item.value);
            if (Number(item.value) === selectedValue) option.selected = true;
            select.appendChild(option);
        });
        select.addEventListener("change", function () {
            onChange(Number(select.value));
        });
        label.appendChild(select);
        return label;
    }

    function renderPicker(picker) {
        const state = picker.state;
        const days = getJalaliYearMonths(state.year)[state.month - 1];
        const fragment = document.createDocumentFragment();
        const header = createElement("div", "sjd-header");
        header.appendChild(createActionButton("«", "prev-year", "سال قبل", "sjd-nav-button sjd-year-nav"));
        header.appendChild(createActionButton("‹", "prev-month", "ماه قبل", "sjd-nav-button sjd-month-nav"));
        header.appendChild(createElement("strong", "sjd-title", MONTH_NAMES[state.month - 1] + " " + toPersianDigits(state.year)));
        header.appendChild(createActionButton("›", "next-month", "ماه بعد", "sjd-nav-button sjd-month-nav"));
        header.appendChild(createActionButton("»", "next-year", "سال بعد", "sjd-nav-button sjd-year-nav"));
        fragment.appendChild(header);

        const selectors = createElement("div", "sjd-selectors");
        selectors.appendChild(createSelect(
            "انتخاب ماه",
            "sjd-month-select",
            MONTH_NAMES.map(function (name, index) { return { value: index + 1, label: name }; }),
            state.month,
            function (month) { state.month = month; renderPicker(picker); }
        ));
        const yearOptions = [];
        for (let year = MIN_JALALI_YEAR; year <= MAX_JALALI_YEAR; year += 1) {
            yearOptions.push({ value: year, label: toPersianDigits(year) });
        }
        selectors.appendChild(createSelect(
            "انتخاب سال",
            "sjd-year-select",
            yearOptions,
            state.year,
            function (year) { state.year = year; renderPicker(picker); }
        ));
        fragment.appendChild(selectors);

        const grid = createElement("div", "sjd-grid");
        grid.setAttribute("role", "grid");
        WEEK_DAYS.forEach(function (dayName) {
            const dayHeader = createElement("span", "sjd-weekday", dayName);
            dayHeader.setAttribute("role", "columnheader");
            grid.appendChild(dayHeader);
        });

        const firstWeekday = days[0].weekday;
        for (let blank = 0; blank < firstWeekday; blank += 1) {
            const spacer = createElement("span", "sjd-day-empty");
            spacer.setAttribute("aria-hidden", "true");
            grid.appendChild(spacer);
        }

        const selected = parseInputDate(picker.input.value);
        let today = null;
        try { today = getTehranJalaliToday(); } catch (error) { /* Today marker is optional. */ }

        days.forEach(function (item) {
            const isSelected = selected && selected.year === state.year &&
                selected.month === state.month && selected.day === item.day;
            const isToday = today && today.year === state.year &&
                today.month === state.month && today.day === item.day;
            const classes = ["sjd-day"];
            if (isSelected) classes.push("is-selected");
            if (isToday) classes.push("is-today");
            const button = createElement("button", classes.join(" "), toPersianDigits(item.day));
            button.type = "button";
            button.dataset.day = String(item.day);
            button.setAttribute("role", "gridcell");
            button.setAttribute("aria-label", toPersianDigits(state.year + "/" + pad2(state.month) + "/" + pad2(item.day)));
            button.addEventListener("click", function () {
                setInputDate(picker, { year: state.year, month: state.month, day: item.day });
            });
            grid.appendChild(button);
        });

        // Seven weekday headers + 42 date cells = a stable 7 x 7 grid.
        while (grid.children.length < 49) {
            const spacer = createElement("span", "sjd-day-empty");
            spacer.setAttribute("aria-hidden", "true");
            grid.appendChild(spacer);
        }
        fragment.appendChild(grid);

        const footer = createElement("div", "sjd-footer");
        const todayButton = createActionButton("امروز", "today", "انتخاب امروز", "sjd-footer-button");
        const clearButton = createActionButton("پاک کردن", "clear", "پاک کردن تاریخ", "sjd-footer-button sjd-clear-button");
        footer.appendChild(todayButton);
        footer.appendChild(clearButton);
        fragment.appendChild(footer);

        picker.popup.replaceChildren(fragment);
        picker.popup.querySelectorAll("[data-action]").forEach(function (button) {
            button.addEventListener("click", function () {
                const action = button.dataset.action;
                if (action === "prev-year") changeYear(picker, -1);
                else if (action === "next-year") changeYear(picker, 1);
                else if (action === "prev-month") changeMonth(picker, -1);
                else if (action === "next-month") changeMonth(picker, 1);
                else if (action === "today") {
                    try { setInputDate(picker, getTehranJalaliToday()); }
                    catch (error) { console.error("Unable to read today's Jalali date.", error); }
                } else if (action === "clear") {
                    picker.input.value = "";
                    picker.input.dispatchEvent(new Event("input", { bubbles: true }));
                    picker.input.dispatchEvent(new Event("change", { bubbles: true }));
                    closePicker(picker);
                }
            });
        });

        const minYear = state.year <= MIN_JALALI_YEAR;
        const maxYear = state.year >= MAX_JALALI_YEAR;
        picker.popup.querySelector('[data-action="prev-year"]').disabled = minYear;
        picker.popup.querySelector('[data-action="next-year"]').disabled = maxYear;
        picker.popup.querySelector('[data-action="prev-month"]').disabled = minYear && state.month === 1;
        picker.popup.querySelector('[data-action="next-month"]').disabled = maxYear && state.month === 12;

        if (!picker.popup.hidden) updatePopupPosition(picker);
    }

    function openPicker(picker) {
        if (activePicker && activePicker !== picker) closePicker(activePicker);
        activePicker = picker;

        let initial = null;
        try { initial = parseInputDate(picker.input.value); }
        catch (error) { initial = null; }
        if (!initial) {
            try { initial = getTehranJalaliToday(); }
            catch (error) {
                console.error("This browser does not support the Persian calendar.", error);
                return;
            }
        }
        picker.state = { year: initial.year, month: initial.month };
        picker.popup.hidden = false;
        picker.trigger.setAttribute("aria-expanded", "true");
        renderPicker(picker);
        updatePopupPosition(picker);
    }

    function initializeIntakeDateInput(input) {
        if (!input || input.dataset.secretariatJalaliPickerReady === "1") return;
        if (!input.parentNode) return;

        // This field is owned by our in-project picker, never by the CDN picker.
        // Remove data-jdp before the legacy startWatch() is called.
        input.removeAttribute("data-jdp");
        input.setAttribute("data-secretariat-jalali-picker", "");

        const wrapper = createElement("div", "sjd-input-wrap");
        const trigger = createElement("button", "sjd-trigger", "▦");
        trigger.type = "button";
        trigger.title = "باز کردن تقویم شمسی";
        trigger.setAttribute("aria-label", "باز کردن تقویم شمسی");
        trigger.setAttribute("aria-haspopup", "dialog");
        trigger.setAttribute("aria-expanded", "false");

        input.parentNode.insertBefore(wrapper, input);
        wrapper.appendChild(input);
        wrapper.appendChild(trigger);

        const popup = createElement("div", "sjd-popup");
        popup.hidden = true;
        popup.setAttribute("role", "dialog");
        popup.setAttribute("aria-label", "انتخاب تاریخ شمسی");
        document.body.appendChild(popup);

        const picker = {
            input: input,
            trigger: trigger,
            wrapper: wrapper,
            popup: popup,
            state: getTehranJalaliToday()
        };

        input.addEventListener("focus", function () { openPicker(picker); });
        input.addEventListener("click", function () { openPicker(picker); });
        input.addEventListener("keydown", function (event) {
            if (event.key === "ArrowDown") {
                event.preventDefault();
                openPicker(picker);
            }
        });
        trigger.addEventListener("click", function (event) {
            event.preventDefault();
            if (activePicker === picker && !popup.hidden) closePicker(picker);
            else openPicker(picker);
        });

        // Set only after every wrapper, popup and listener has been installed.
        input.dataset.secretariatJalaliPickerReady = "1";
    }

    function installGlobalPickerEvents() {
        if (window.__secretariatJalaliPickerEventsInstalled) return;
        window.__secretariatJalaliPickerEventsInstalled = true;

        document.addEventListener("pointerdown", function (event) {
            if (!activePicker) return;
            const target = event.target;
            if (activePicker.popup.contains(target) || activePicker.wrapper.contains(target)) return;
            closePicker(activePicker);
        });

        document.addEventListener("keydown", function (event) {
            if (event.key === "Escape" && activePicker) closePicker(activePicker);
        });

        window.addEventListener("resize", function () {
            if (activePicker) updatePopupPosition(activePicker);
        });
        window.addEventListener("scroll", function () {
            if (activePicker) updatePopupPosition(activePicker);
        }, true);
    }

    function initializeLegacyDatepickers() {
        if (window.__secretariatLegacyDatepickersStarted) return;
        if (!window.jalaliDatepicker || typeof window.jalaliDatepicker.startWatch !== "function") return;
        if (!document.querySelector(LEGACY_DATE_INPUTS)) return;

        const options = {
            selector: LEGACY_DATE_INPUTS,
            date: true,
            time: true,
            hasSecond: "attr",
            persianDigits: true,
            showTodayBtn: true,
            autoShow: true,
            autoHide: true,
            hideAfterChange: true,
            changeMonthRotateYear: true,
            useDropdownYears: true,
            zIndex: 2050,
            minuteIncrement: 1,
            separatorChars: {
                date: "/",
                between: " ",
                time: ":",
                targetDate: "-",
                targetBetween: " ",
                targetTime: ":"
            }
        };
        try {
            options.today = getTehranJalaliToday();
        } catch (error) {
            // The third-party picker can still initialize with its own today value.
        }
        window.jalaliDatepicker.startWatch(options);
        window.__secretariatLegacyDatepickersStarted = true;
    }

    function initializeIntakeInputs(root) {
        const scope = root && root.querySelectorAll ? root : document;
        const inputs = [];
        if (root && root.nodeType === 1 && root.matches && root.matches(INTAKE_DATE_INPUTS)) {
            inputs.push(root);
        }
        scope.querySelectorAll(INTAKE_DATE_INPUTS).forEach(function (input) {
            inputs.push(input);
        });
        inputs.forEach(function (input) {
            try {
                initializeIntakeDateInput(input);
            } catch (error) {
                console.error("Failed to initialize Secretariat Jalali date input:", error);
            }
        });
    }

    function observeDynamicIntakeInputs() {
        if (window.__secretariatJalaliDatepickerObserver || !document.documentElement) return;
        const observer = new MutationObserver(function (records) {
            records.forEach(function (record) {
                record.addedNodes.forEach(function (node) {
                    if (node.nodeType === 1) initializeIntakeInputs(node);
                });
            });
        });
        observer.observe(document.documentElement, { childList: true, subtree: true });
        window.__secretariatJalaliDatepickerObserver = observer;
    }

    function boot() {
        initializeIntakeInputs(document);
        installGlobalPickerEvents();
        initializeLegacyDatepickers();
        observeDynamicIntakeInputs();
    }

    // Run now as well as after DOMContentLoaded. Per-input guards make this safe
    // when the script is included twice or an older copy ran earlier.
    boot();
    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", boot, { once: true });
    }
})();
