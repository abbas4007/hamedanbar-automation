(function () {
    "use strict";

    function initIntakeLetterEditor() {
        const form = document.querySelector("form.intake-form");
        if (!form || form.dataset.intakeEditorInitialized === "true") return;

        const editorElement = form.querySelector("#intake-letter-editor");
        const fallback = form.querySelector("#intake-letter-body-fallback");
        const sourceField = form.querySelector("#id_body, [name=\"body\"]");
        const status = form.querySelector("#intake-letter-editor-status");

        if (!editorElement || !fallback || !sourceField) return;

        function showFallback(message) {
            editorElement.hidden = true;
            fallback.hidden = false;
            if (status) {
                if (message) status.textContent = message;
                status.hidden = false;
            }
            sourceField.classList.add("form-control");
            if (sourceField.tagName === "TEXTAREA") sourceField.rows = 12;
        }

        if (typeof window.Quill !== "function") {
            showFallback("ویرایشگر بارگذاری نشد؛ می‌توانید متن را در کادر ساده زیر وارد کنید.");
            return;
        }

        try {
            // Quill must measure a visible container during initialization.
            editorElement.hidden = false;
            const quill = new window.Quill(editorElement, {
                theme: "snow",
                modules: {
                    toolbar: [
                        [{ header: [1, 2, 3, false] }],
                        ["bold", "italic", "underline", "strike"],
                        [{ list: "ordered" }, { list: "bullet" }],
                        [{ direction: "rtl" }, { align: [] }],
                        ["blockquote", "link"],
                        ["clean"]
                    ]
                },
                formats: ["header", "bold", "italic", "underline", "strike", "list", "direction", "align", "blockquote", "link"],
                placeholder: "متن نامه را وارد کنید..."
            });

            const existingValue = (sourceField.value || "").trim();
            if (existingValue) {
                quill.clipboard.dangerouslyPasteHTML(existingValue, "silent");
            }

            quill.root.setAttribute("dir", "rtl");
            quill.root.style.textAlign = "right";
            quill.root.setAttribute("aria-label", "متن نامه");

            function syncSource() {
                sourceField.value = quill.getText().trim() ? quill.root.innerHTML : "";
            }

            quill.on("text-change", syncSource);
            form.addEventListener("submit", syncSource, true);

            fallback.hidden = true;
            if (status) status.hidden = true;
            form.dataset.intakeEditorInitialized = "true";
            syncSource();
        } catch (error) {
            console.error("Could not initialize the secretariat letter editor.", error);
            showFallback("راه‌اندازی ویرایشگر با مشکل روبه‌رو شد؛ می‌توانید متن را در کادر ساده زیر وارد کنید.");
        }
    }

    // The script is included after the form markup and after quill.js.
    // Run now so initialization does not depend on defer/DOMContentLoaded ordering.
    if (document.readyState === "loading" && !document.querySelector("form.intake-form")) {
        document.addEventListener("DOMContentLoaded", initIntakeLetterEditor, { once: true });
    } else {
        initIntakeLetterEditor();
    }
})();
