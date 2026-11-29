(() => {
    "use strict";

    const form = document.getElementById("online-request-form");
    const editorElement = document.getElementById("online-request-editor");
    const sourceField = document.getElementById("id_body_html");

    if (!form || !editorElement || !sourceField || typeof window.Quill === "undefined") {
        // The textarea remains available as a safe fallback if local Quill files
        // have not yet been installed or JavaScript is unavailable.
        if (sourceField) {
            sourceField.classList.remove("d-none");
            sourceField.rows = 10;
        }
        return;
    }

    const toolbar = [
        [{ header: [1, 2, 3, false] }],
        ["bold", "italic", "underline", "strike"],
        [{ list: "ordered" }, { list: "bullet" }],
        [{ direction: "rtl" }, { align: [] }],
        ["blockquote", "link"],
        ["clean"],
    ];

    const quill = new window.Quill(editorElement, {
        theme: "snow",
        modules: { toolbar },
        placeholder: "متن درخواست خود را با جزئیات بنویسید...",
        formats: ["header", "bold", "italic", "underline", "strike", "list", "direction", "align", "blockquote", "link"],
    });
    window.onlineRequestQuill = quill;

    if (sourceField.value.trim()) {
        quill.clipboard.dangerouslyPasteHTML(sourceField.value, "silent");
    }
    quill.root.setAttribute("dir", "rtl");
    quill.root.style.textAlign = "right";
    // The textarea is visually hidden once Quill is active. Keep required-field
    // validation on the server to avoid browser "not focusable" errors.
    sourceField.required = false;

    const fallback = sourceField.closest("#online-request-fallback");
    if (fallback) fallback.hidden = true;
    editorElement.hidden = false;

    form.addEventListener("submit", () => {
        sourceField.value = quill.root.innerHTML;
    });
})();
