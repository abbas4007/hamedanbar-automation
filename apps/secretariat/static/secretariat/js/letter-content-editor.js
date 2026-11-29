(function () {
    "use strict";

    function bootLetterContentEditor() {
        const form = document.getElementById("letter-content-edit-form");
        const editorElement = document.getElementById("letter-content-editor");
        const sourceField = document.getElementById("id_body");
        const fallback = document.getElementById("letter-content-fallback");

        if (!form || !editorElement || !sourceField) return;
        if (typeof window.Quill !== "function") {
            if (fallback) fallback.hidden = false;
            sourceField.rows = 12;
            return;
        }

        try {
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
                placeholder: "متن نامه را وارد یا ویرایش کنید..."
            });

            if (sourceField.value.trim()) quill.clipboard.dangerouslyPasteHTML(sourceField.value, "silent");
            quill.root.setAttribute("dir", "rtl");
            quill.root.style.textAlign = "right";

            const syncSource = function () { sourceField.value = quill.root.innerHTML; };
            quill.on("text-change", syncSource);
            form.addEventListener("submit", syncSource);

            if (fallback) fallback.hidden = true;
            editorElement.hidden = false;
            syncSource();
        } catch (error) {
            console.error("Could not initialize the delivery letter editor.", error);
            if (fallback) fallback.hidden = false;
            editorElement.hidden = true;
        }
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", bootLetterContentEditor, { once: true });
    } else {
        bootLetterContentEditor();
    }
})();
