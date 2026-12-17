(() => {
  "use strict";
  const root = document.querySelector("[data-pwa-controls]");
  if (!root || root.dataset.authenticated !== "1") return;

  const installButton = root.querySelector("[data-pwa-install]");
  const enableButton = root.querySelector("[data-pwa-enable]");
  const disableButton = root.querySelector("[data-pwa-disable]");
  const status = root.querySelector("[data-pwa-status]");
  let installPrompt = null;
  let registration = null;
  let vapidPublicKey = "";
  root.hidden = false;

  function showStatus(message) {
    if (status) status.textContent = message || "";
  }
  function urlBase64ToUint8Array(value) {
    const padding = "=".repeat((4 - value.length % 4) % 4);
    const base64 = (value + padding).replace(/-/g, "+").replace(/_/g, "/");
    const raw = atob(base64);
    return Uint8Array.from([...raw].map((character) => character.charCodeAt(0)));
  }
  function csrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    if (meta && meta.content) return meta.content;
    const match = document.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }
  async function postJson(url, payload) {
    const response = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
      body: JSON.stringify(payload)
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
  }
  function updateButtons(subscription) {
    const permissionDenied = "Notification" in window && Notification.permission === "denied";
    if (enableButton) enableButton.hidden = !vapidPublicKey || !registration || !("PushManager" in window) || Boolean(subscription) || permissionDenied;
    if (disableButton) disableButton.hidden = !subscription;
  }

  async function start() {
    if (!("serviceWorker" in navigator)) {
      showStatus("این مرورگر از PWA پشتیبانی نمی‌کند.");
      return;
    }
    try {
      const configResponse = await fetch("/pwa/config/", { credentials: "same-origin", cache: "no-store" });
      if (!configResponse.ok) return;
      const config = await configResponse.json();
      vapidPublicKey = config.publicKey || "";
      registration = await navigator.serviceWorker.register("/service-worker.js", { scope: "/" });
      await navigator.serviceWorker.ready;
      const subscription = registration.pushManager ? await registration.pushManager.getSubscription() : null;
      if (subscription && vapidPublicKey) {
        try { await postJson("/pwa/subscriptions/", subscription.toJSON()); } catch (_) { /* next page visit can resync */ }
      }
      updateButtons(subscription);
      if (!vapidPublicKey) showStatus("نصب PWA فعال است؛ اعلان Push پس از تنظیم کلیدهای سرور فعال می‌شود.");
      else if (subscription) showStatus("اعلان‌های این دستگاه فعال است.");
      else if ("Notification" in window && Notification.permission === "denied") showStatus("اجازه اعلان در مرورگر مسدود است؛ آن را از تنظیمات سایت فعال کنید.");
      else showStatus("برای دریافت اعلان روی این دستگاه، اعلان‌ها را فعال کنید.");
    } catch (error) {
      showStatus("راه‌اندازی اعلان این دستگاه انجام نشد. اتصال امن HTTPS را بررسی کنید.");
    }
  }

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    installPrompt = event;
    if (installButton) installButton.hidden = false;
  });
  window.addEventListener("appinstalled", () => {
    installPrompt = null;
    if (installButton) installButton.hidden = true;
    showStatus("سامانه روی این دستگاه نصب شد.");
  });

  if (installButton) installButton.addEventListener("click", async () => {
    if (!installPrompt) return;
    installPrompt.prompt();
    await installPrompt.userChoice;
    installPrompt = null;
    installButton.hidden = true;
  });

  if (enableButton) enableButton.addEventListener("click", async () => {
    try {
      if (!registration || !vapidPublicKey) throw new Error("push_not_configured");
      const permission = await Notification.requestPermission();
      if (permission !== "granted") throw new Error("permission_not_granted");
      let subscription = await registration.pushManager.getSubscription();
      if (!subscription) {
        subscription = await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlBase64ToUint8Array(vapidPublicKey)
        });
      }
      await postJson("/pwa/subscriptions/", subscription.toJSON());
      updateButtons(subscription);
      showStatus("اعلان‌های این دستگاه با موفقیت فعال شد.");
    } catch (error) {
      showStatus("فعال‌سازی اعلان انجام نشد؛ مجوز مرورگر و اتصال HTTPS را بررسی کنید.");
    }
  });

  if (disableButton) disableButton.addEventListener("click", async () => {
    try {
      const subscription = registration && registration.pushManager ? await registration.pushManager.getSubscription() : null;
      if (subscription) {
        await postJson("/pwa/subscriptions/delete/", { endpoint: subscription.endpoint });
        await subscription.unsubscribe();
      }
      updateButtons(null);
      showStatus("اعلان‌های این دستگاه غیرفعال شد.");
    } catch (_) {
      showStatus("غیرفعال‌سازی اعلان کامل نشد.");
    }
  });

  start();
})();
