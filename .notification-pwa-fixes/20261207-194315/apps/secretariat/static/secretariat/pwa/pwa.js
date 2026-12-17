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
  let currentSubscription = null;
  let expanded = false;

  // Keep the control unobtrusive after setup. Users can reopen it from this bell.
  const toggleButton = document.createElement("button");
  toggleButton.type = "button";
  toggleButton.className = "pwa-controls-toggle";
  toggleButton.dataset.pwaToggle = "";
  toggleButton.setAttribute("aria-label", "تنظیمات نصب و اعلان‌ها");
  toggleButton.setAttribute("aria-expanded", "false");
  toggleButton.title = "تنظیمات نصب و اعلان‌ها";
  toggleButton.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4"/></svg>';
  root.prepend(toggleButton);
  root.hidden = false;

  function showStatus(message) {
    if (status) status.textContent = message || "";
  }

  function setExpanded(value) {
    expanded = Boolean(value);
    root.classList.toggle("is-expanded", expanded);
    toggleButton.setAttribute("aria-expanded", expanded ? "true" : "false");
  }

  function urlBase64ToUint8Array(value) {
    const padding = "=".repeat((4 - value.length % 4) % 4);
    const base64 = (value + padding).replace(/-/g, "+").replace(/_/g, "/");
    const raw = atob(base64);
    return Uint8Array.from([...raw].map((character) => character.charCodeAt(0)));
  }

  function csrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    if (meta && meta.content && meta.content !== "NOTPROVIDED") return meta.content;
    const match = document.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  async function postJson(url, payload) {
    const response = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": csrfToken(),
        "X-Requested-With": "XMLHttpRequest"
      },
      body: JSON.stringify(payload)
    });
    let data = {};
    try { data = await response.json(); } catch (_) { /* handled below */ }
    if (!response.ok || data.ok === false) {
      const error = new Error(data.error || `HTTP ${response.status}`);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function updateButtons(subscription) {
    currentSubscription = subscription || null;
    const permissionDenied = "Notification" in window && Notification.permission === "denied";
    const canPush = Boolean(
      vapidPublicKey && registration && registration.pushManager &&
      ("PushManager" in window) && ("Notification" in window) && !permissionDenied
    );
    if (enableButton) enableButton.hidden = !canPush || Boolean(currentSubscription);
    if (disableButton) disableButton.hidden = !currentSubscription;
    root.dataset.pushActive = currentSubscription ? "1" : "0";
    toggleButton.classList.toggle("is-active", Boolean(currentSubscription));
    toggleButton.title = currentSubscription ? "اعلان این دستگاه فعال است؛ تنظیمات" : "تنظیمات نصب و اعلان‌ها";
    toggleButton.setAttribute("aria-label", toggleButton.title);
  }

  function explainError(error, fallback) {
    if (error && error.status === 403) return "نشست کاربری یا CSRF منقضی شده است؛ صفحه را تازه‌سازی و دوباره تلاش کنید.";
    if (error && error.status === 400) return "اطلاعات اشتراک Push معتبر نیست؛ اعلان‌ها را دوباره فعال کنید.";
    if (error && error.message === "permission_not_granted") return "اجازه اعلان در مرورگر داده نشد.";
    if (error && error.message === "push_not_configured") return "تنظیمات Push سرور کامل نیست.";
    return fallback;
  }

  async function start() {
    if (!("serviceWorker" in navigator)) {
      showStatus("این مرورگر از PWA پشتیبانی نمی‌کند.");
      setExpanded(true);
      return;
    }

    try {
      const configResponse = await fetch("/pwa/config/", {
        credentials: "same-origin",
        cache: "no-store",
        headers: { "X-Requested-With": "XMLHttpRequest" }
      });
      if (!configResponse.ok) throw new Error(`config_http_${configResponse.status}`);
      const config = await configResponse.json();
      vapidPublicKey = config.enabled ? (config.publicKey || "") : "";

      registration = await navigator.serviceWorker.register("/service-worker.js", {
        scope: "/",
        updateViaCache: "none"
      });
      await navigator.serviceWorker.ready;

      let subscription = registration.pushManager
        ? await registration.pushManager.getSubscription()
        : null;

      if (subscription && vapidPublicKey) {
        // A browser subscription alone is not enough: confirm it exists server-side.
        await postJson("/pwa/subscriptions/", subscription.toJSON());
      }

      updateButtons(subscription);
      if (!vapidPublicKey) {
        showStatus("نصب PWA فعال است؛ تنظیمات Push سرور کامل نیست.");
        setExpanded(true);
      } else if (subscription) {
        showStatus("اعلان‌های این دستگاه فعال است.");
        // Avoid leaving a large, permanent status strip over the application.
        setExpanded(false);
      } else if (!("PushManager" in window) || !("Notification" in window)) {
        showStatus("این مرورگر از اعلان Push پشتیبانی نمی‌کند.");
        setExpanded(true);
      } else if (Notification.permission === "denied") {
        showStatus("اجازه اعلان در مرورگر مسدود است؛ آن را از تنظیمات سایت فعال کنید.");
        setExpanded(true);
      } else {
        showStatus("برای دریافت اعلان روی این دستگاه، اعلان‌ها را فعال کنید.");
        setExpanded(true);
      }
    } catch (error) {
      updateButtons(null);
      showStatus(explainError(error, "همگام‌سازی اعلان این دستگاه انجام نشد؛ صفحه را تازه‌سازی کنید."));
      setExpanded(true);
    }
  }

  toggleButton.addEventListener("click", () => setExpanded(!expanded));

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    installPrompt = event;
    if (installButton) installButton.hidden = false;
    setExpanded(true);
  });

  window.addEventListener("appinstalled", () => {
    installPrompt = null;
    if (installButton) installButton.hidden = true;
    showStatus("سامانه روی این دستگاه نصب شد.");
    if (currentSubscription) setExpanded(false);
  });

  if (installButton) installButton.addEventListener("click", async () => {
    if (!installPrompt) return;
    try {
      installPrompt.prompt();
      await installPrompt.userChoice;
    } finally {
      installPrompt = null;
      installButton.hidden = true;
      if (currentSubscription) setExpanded(false);
    }
  });

  if (enableButton) enableButton.addEventListener("click", async () => {
    enableButton.disabled = true;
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
      setExpanded(false);
    } catch (error) {
      const actual = registration && registration.pushManager
        ? await registration.pushManager.getSubscription().catch(() => null)
        : null;
      updateButtons(actual);
      showStatus(explainError(error, "فعال‌سازی اعلان انجام نشد؛ مجوز مرورگر، نشست کاربری و اتصال امن را بررسی کنید."));
      setExpanded(true);
    } finally {
      if (enableButton) enableButton.disabled = false;
    }
  });

  if (disableButton) disableButton.addEventListener("click", async () => {
    disableButton.disabled = true;
    try {
      const subscription = registration && registration.pushManager
        ? await registration.pushManager.getSubscription()
        : null;
      if (subscription) {
        // Deactivate server-side first, then unsubscribe this browser endpoint.
        await postJson("/pwa/subscriptions/delete/", { endpoint: subscription.endpoint });
        const removed = await subscription.unsubscribe();
        const actual = await registration.pushManager.getSubscription();
        updateButtons(actual);
        if (actual || removed === false) {
          showStatus("اشتراک مرورگر هنوز فعال است؛ دوباره تلاش کنید یا مجوز سایت را بررسی کنید.");
          setExpanded(true);
          return;
        }
      } else {
        updateButtons(null);
      }
      showStatus("اعلان‌های این دستگاه غیرفعال شد.");
      setExpanded(false);
    } catch (error) {
      const actual = registration && registration.pushManager
        ? await registration.pushManager.getSubscription().catch(() => null)
        : null;
      updateButtons(actual);
      showStatus(explainError(error, "غیرفعال‌سازی کامل نشد؛ اتصال را بررسی و دوباره تلاش کنید."));
      setExpanded(true);
    } finally {
      if (disableButton) disableButton.disabled = false;
    }
  });

  start();
})();
