(() => {
    "use strict";

    const form = document.getElementById("online-request-form");
    const typeSelect = document.getElementById("id_request_type");
    const subjectField = document.getElementById("id_subject");
    const bodyField = document.getElementById("id_body_html");
    const formDataField = document.getElementById("id_form_data");
    const panel = document.getElementById("online-request-template-panel");
    const fieldsContainer = document.getElementById("online-request-dynamic-fields");
    const titleElement = document.getElementById("online-request-template-title");
    const descriptionElement = document.getElementById("online-request-template-description");
    const documentsElement = document.getElementById("online-request-required-documents");
    const generateButton = document.getElementById("generate-online-request-body");
    const templatesNode = document.getElementById("online-request-templates-data");
    const memberNode = document.getElementById("online-request-member-data");

    if (!form || !typeSelect || !formDataField || !panel || !templatesNode || !memberNode) return;

    const validationNotice = document.createElement("div");
    validationNotice.className = "small text-danger mt-2";
    validationNotice.setAttribute("role", "alert");
    fieldsContainer.insertAdjacentElement("afterend", validationNotice);

    let templates = {};
    let memberContext = {};
    try {
        templates = JSON.parse(templatesNode.textContent || "{}") || {};
        memberContext = JSON.parse(memberNode.textContent || "{}") || {};
    } catch (_error) {
        return;
    }

    let activeTemplate = null;
    let previousType = typeSelect.value;
    let savedAnswers = {};
    try {
        const parsed = JSON.parse(formDataField.value || "{}");
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
            savedAnswers = Object.fromEntries(
                Object.entries(parsed).filter(([key]) => !key.startsWith("_template_"))
            );
        }
    } catch (_error) {
        savedAnswers = {};
    }

    const quill = window.onlineRequestQuill || null;
    const getBodyHtml = () => quill ? quill.root.innerHTML : (bodyField ? bodyField.value : "");
    const setBodyHtml = (html) => {
        if (quill) {
            quill.clipboard.dangerouslyPasteHTML(html || "", "api");
        } else if (bodyField) {
            bodyField.value = html || "";
        }
    };
    const bodyHasText = () => {
        const holder = document.createElement("div");
        holder.innerHTML = getBodyHtml();
        return (holder.textContent || "").trim().length > 0;
    };
    const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[char]));

    function collectAnswers() {
        const answers = {};
        fieldsContainer.querySelectorAll("[data-template-field]").forEach((control) => {
            const name = control.getAttribute("data-template-field");
            answers[name] = control.type === "checkbox" ? control.checked : control.value.trim();
        });
        return answers;
    }

    function saveAnswers() {
        formDataField.value = JSON.stringify(collectAnswers());
    }

    function buildControl(field, value) {
        const wrapper = document.createElement("div");
        wrapper.className = field.type === "checkbox" ? "col-12" : "col-12 col-md-6";
        const inner = document.createElement("div");
        inner.className = field.type === "checkbox" ? "form-check" : "portal-form-section mb-0";

        let control;
        if (field.type === "textarea") {
            control = document.createElement("textarea");
            control.rows = 3;
            control.className = "form-control";
        } else if (field.type === "select") {
            control = document.createElement("select");
            control.className = "form-select";
            const placeholder = document.createElement("option");
            placeholder.value = "";
            placeholder.textContent = "انتخاب کنید";
            control.appendChild(placeholder);
            (field.options || []).forEach((option) => {
                const item = document.createElement("option");
                item.value = option.value;
                item.textContent = option.label;
                control.appendChild(item);
            });
        } else if (field.type === "checkbox") {
            control = document.createElement("input");
            control.type = "checkbox";
            control.className = "form-check-input";
        } else {
            control = document.createElement("input");
            control.type = field.type === "number" ? "number" : (field.type === "date" ? "text" : "text");
            control.className = "form-control";
            if (field.type === "date") control.placeholder = "مثلاً ۱۴۰۵/۰۹/۰۵";
            if (field.type === "number") control.inputMode = "decimal";
        }

        control.setAttribute("data-template-field", field.name);
        control.name = `template_${field.name}`;
        if (field.required) control.required = true;
        if (field.type === "checkbox") control.checked = value === true || value === "true" || value === "1";
        else control.value = value == null ? "" : String(value);

        const label = document.createElement("label");
        label.className = field.type === "checkbox" ? "form-check-label" : "portal-form-label";
        label.textContent = field.label || field.name;
        if (field.type !== "checkbox") {
            label.htmlFor = control.id = `id_template_${field.name}`;
            inner.appendChild(label);
        }
        inner.appendChild(control);
        if (field.type === "checkbox") inner.appendChild(label);
        if (field.help_text) {
            const help = document.createElement("div");
            help.className = "portal-help mt-1";
            help.textContent = field.help_text;
            inner.appendChild(help);
        }
        wrapper.appendChild(inner);
        return wrapper;
    }

    function renderTemplate(template) {
        activeTemplate = template || null;
        fieldsContainer.replaceChildren();
        if (!template) {
            panel.hidden = true;
            formDataField.value = "{}";
            return;
        }

        panel.hidden = false;
        titleElement.textContent = template.title || "دستیار تنظیم درخواست";
        descriptionElement.textContent = template.description || "پاسخ‌های زیر برای تکمیل متن پیشنهادی استفاده می‌شوند.";
        (template.fields_schema || []).forEach((field) => {
            fieldsContainer.appendChild(buildControl(field, savedAnswers[field.name]));
        });

        const documents = template.required_documents || [];
        documentsElement.replaceChildren();
        documentsElement.hidden = documents.length === 0;
        if (documents.length) {
            const heading = document.createElement("strong");
            heading.textContent = "مدارک موردنیاز (در صورت لزوم همراه درخواست پیوست کنید):";
            documentsElement.appendChild(heading);
            const list = document.createElement("ul");
            list.className = "mb-0 mt-1 pe-3";
            documents.forEach((documentTitle) => {
                const item = document.createElement("li");
                item.textContent = documentTitle;
                list.appendChild(item);
            });
            documentsElement.appendChild(list);
        }
        saveAnswers();
    }

    function renderTokens(source, answers) {
        // Conditional blocks allow a template to omit fields the lawyer is not changing.
        const prepared = String(source || "").replace(
            /\[\[if:field:([a-z][a-z0-9_]*)\]\]([\s\S]*?)\[\[endif:field:\1\]\]/g,
            (_match, fieldName, content) => String(answers[fieldName] ?? "").trim() ? content : ""
        );
        return prepared.replace(/\[\[(member\.[a-z_]+|today|field:[a-z][a-z0-9_]*)\]\]/g, (_match, token) => {
            let value = "";
            if (token === "today") value = memberContext.today || "";
            else if (token.startsWith("member.")) value = (memberContext.member || {})[token.slice(7)] || "";
            else if (token.startsWith("field:")) value = answers[token.slice(6)] ?? "";
            if (typeof value === "boolean") value = value ? "بله" : "خیر";
            const rendered = escapeHtml(value).replace(/\r?\n/g, "<br>");
            return rendered || "…………";
        });
    }

    function hasContactChange(answers) {
        return ["new_office_address", "new_fixed_phone", "new_mobile"].some(
            (name) => String(answers[name] ?? "").trim().length > 0
        );
    }

    function generateBody() {
        if (!activeTemplate) return;

        const answers = collectAnswers();
        const invalid = fieldsContainer.querySelector(":invalid");
        if (invalid) {
            invalid.focus();
            invalid.reportValidity();
            return;
        }
        const body = renderTokens(activeTemplate.body_template, answers);
        setBodyHtml(body);
        if (subjectField && activeTemplate.default_subject) {
            const subject = renderTokens(activeTemplate.default_subject, answers).replace(/<[^>]*>/g, "");
            subjectField.value = subject;
        }
        saveAnswers();
    }

    function selectTemplate() {
        const selected = templates[typeSelect.value] || null;
        if (selected === activeTemplate) return;
        const hadBodyText = bodyHasText();
        activeTemplate = selected;
        savedAnswers = {};
        renderTemplate(selected);
        previousType = typeSelect.value;
        if (selected) {
            if (subjectField) subjectField.value = selected.default_subject || "";
            if (hadBodyText) setBodyHtml("");
            generateBody();
        } else {
            formDataField.value = "{}";
        }
    }

    typeSelect.addEventListener("change", selectTemplate);
    fieldsContainer.addEventListener("input", () => {
        validationNotice.textContent = "";
        saveAnswers();
    });
    fieldsContainer.addEventListener("change", () => {
        validationNotice.textContent = "";
        saveAnswers();
    });
    if (generateButton) generateButton.addEventListener("click", generateBody);
    form.addEventListener("submit", (event) => {
        const answers = collectAnswers();
        saveAnswers();
        validationNotice.textContent = "";
        if (activeTemplate && activeTemplate.code === "contact_information_change" && !hasContactChange(answers)) {
            event.preventDefault();
            validationNotice.textContent = "برای ثبت درخواست، دست‌کم یکی از موارد نشانی دفتر، تلفن ثابت یا شماره همراه جدید را وارد کنید.";
            validationNotice.scrollIntoView({ behavior: "smooth", block: "center" });
        }
    });

    if (templates[typeSelect.value]) {
        activeTemplate = templates[typeSelect.value];
        renderTemplate(activeTemplate);
    } else {
        panel.hidden = true;
    }
})();
