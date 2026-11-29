(function () {
    "use strict";

    const canvas = document.getElementById("lawyer-signature-canvas");
    const hidden = document.getElementById("online-request-signature-data");
    const form = document.getElementById("online-request-form");
    const clearButton = document.getElementById("clear-lawyer-signature");
    if (!canvas || !hidden || !form || !clearButton) return;

    const context = canvas.getContext("2d", { willReadFrequently: false });
    let drawing = false;
    let hasInk = false;
    let lastPoint = null;

    context.lineWidth = 4.5;
    context.lineCap = "round";
    context.lineJoin = "round";
    context.strokeStyle = "#18283f";

    function pointFromEvent(event) {
        const rect = canvas.getBoundingClientRect();
        return {
            x: (event.clientX - rect.left) * (canvas.width / rect.width),
            y: (event.clientY - rect.top) * (canvas.height / rect.height),
        };
    }

    function startDrawing(event) {
        event.preventDefault();
        drawing = true;
        hasInk = true;
        lastPoint = pointFromEvent(event);
        canvas.setPointerCapture?.(event.pointerId);
        context.beginPath();
        context.moveTo(lastPoint.x, lastPoint.y);
        context.lineTo(lastPoint.x + 0.1, lastPoint.y + 0.1);
        context.stroke();
    }

    function draw(event) {
        if (!drawing) return;
        event.preventDefault();
        const point = pointFromEvent(event);
        context.beginPath();
        context.moveTo(lastPoint.x, lastPoint.y);
        context.lineTo(point.x, point.y);
        context.stroke();
        lastPoint = point;
    }

    function stopDrawing(event) {
        if (!drawing) return;
        drawing = false;
        lastPoint = null;
        if (event && canvas.hasPointerCapture?.(event.pointerId)) {
            canvas.releasePointerCapture(event.pointerId);
        }
    }

    function clearSignature() {
        context.clearRect(0, 0, canvas.width, canvas.height);
        hidden.value = "";
        drawing = false;
        hasInk = false;
        lastPoint = null;
    }

    canvas.addEventListener("pointerdown", startDrawing);
    canvas.addEventListener("pointermove", draw);
    canvas.addEventListener("pointerup", stopDrawing);
    canvas.addEventListener("pointercancel", stopDrawing);
    canvas.addEventListener("lostpointercapture", stopDrawing);
    clearButton.addEventListener("click", clearSignature);

    form.addEventListener("submit", function (event) {
        if (!hasInk) {
            event.preventDefault();
            alert("ابتدا امضای خود را در کادر مشخص‌شده ترسیم کنید.");
            canvas.scrollIntoView({ behavior: "smooth", block: "center" });
            return;
        }
        hidden.value = canvas.toDataURL("image/png");
        if (!hidden.value || hidden.value.length > 400000) {
            event.preventDefault();
            alert("حجم تصویر امضا بیش از حد مجاز است. امضا را ساده‌تر ترسیم کنید.");
        }
    });

    // Preserve a previously submitted signature when another form field fails validation.
    if (hidden.value && hidden.value.startsWith("data:image/png;base64,")) {
        const image = new Image();
        image.onload = function () {
            context.clearRect(0, 0, canvas.width, canvas.height);
            context.drawImage(image, 0, 0, canvas.width, canvas.height);
            hasInk = true;
        };
        image.src = hidden.value;
    }
})();
