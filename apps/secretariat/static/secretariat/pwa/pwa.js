(() => {
  "use strict";

  // Prevent duplicate boot when a base template includes this asset twice.
  if (window.__HMB_PWA_V4_INITIALIZED__) return;
  window.__HMB_PWA_V4_INITIALIZED__ = true;

  const root = document.querySelector("[data-pwa-controls]");
  if (!root || root.dataset.authenticated !== "1") return;

  const installButton = root.querySelector("[data-pwa-install]");
  const enableButton = root.querySelector("[data-pwa-enable]");
  const disableButton = root.querySelector("[data-pwa-disable]");
  const status = root.querySelector("[data-pwa-status]");
  const userKey = root.dataset.userKey || "browser";
  const dismissedKey = `hmb-pwa-prompt-dismissed-v3:${userKey}`;

  let installPrompt = null;
  let registration = null;
  let vapidPublicKey = "";
  let currentSubscription = null;
  let serverSynced = false;
  let syncError = null;
  let expanded = false;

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

  function wasPromptDismissed() {
    try { return window.localStorage.getItem(dismissedKey) === "1"; }
    catch (_) { return false; }
  }

  function rememberPromptDismissed() {
    try { window.localStorage.setItem(dismissedKey, "1"); }
    catch (_) { /* localStorage may be unavailable in private browsing */ }
  }

  function showStatus(message) {
    if (status) status.textContent = message || "";
  }

  function setExpanded(value) {
    expanded = Boolean(value);
    root.classList.toggle("is-expanded", expanded);
    toggleButton.setAttribute("aria-expanded", expanded ? "true" : "false");
  }

  function panelMessage() {
    if (!vapidPublicKey) return "تنظیمات Push سرور کامل نیست. این بخش بعداً دوباره قابل بررسی است.";
    if (!registration) return "سرویس اعلان این مرورگر در دسترس نیست.";
    if (currentSubscription && !serverSynced) {
      return "اشتراک مرورگر موجود است، اما همگام‌سازی با سرور انجام نشده؛ برای تلاش مجدد روی «همگام‌سازی دوباره» بزنید.";
    }
    if (currentSubscription && serverSynced) return "اعلان‌های این دستگاه فعال است.";
    if ("Notification" in window && Notification.permission === "denied") {
      return "اجازه اعلان در تنظیمات مرورگر مسدود است. ابتدا دسترسی Notifications این سایت را مجاز کنید.";
    }
    return "برای دریافت اعلان‌های سامانه روی این دستگاه، اعلان‌ها را فعال کنید.";
  }

  function updateButtons() {
    const permissionDenied = "Notification" in window && Notification.permission === "denied";
    const canPush = Boolean(
      vapidPublicKey && registration && registration.pushManager &&
      ("PushManager" in window) && ("Notification" in window) && !permissionDenied
    );
    const needsSync = Boolean(currentSubscription && !serverSynced);

    if (enableButton) {
      enableButton.hidden = !canPush || (Boolean(currentSubscription) && !needsSync);
      enableButton.textContent = needsSync ? "همگام‌سازی دوباره" : "فعال‌سازی اعلان‌ها";
      enableButton.disabled = false;
    }
    if (disableButton) {
      disableButton.hidden = !currentSubscription;
      disableButton.disabled = false;
    }

    root.dataset.pushActive = currentSubscription && serverSynced ? "1" : "0";
    toggleButton.classList.toggle("is-active", Boolean(currentSubscription && serverSynced));
    toggleButton.title = currentSubscription && serverSynced
      ? "اعلان این دستگاه فعال است؛ برای تنظیمات کلیک کنید"
      : "تنظیمات نصب و اعلان‌ها";
    toggleButton.setAttribute("aria-label", toggleButton.title);
  }

  function csrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    if (meta && meta.content && meta.content !== "NOTPROVIDED") return meta.content;
    const match = document.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  function urlBase64ToUint8Array(value) {
    const padding = "=".repeat((4 - value.length % 4) % 4);
    const base64 = (value + padding).replace(/-/g, "+").replace(/_/g, "/");
    const raw = atob(base64);
    return Uint8Array.from(raw, (character) => character.charCodeAt(0));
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
    try { data = await response.json(); }
    catch (_) { data = {}; }

    if (!response.ok || data.ok === false) {
      const error = new Error(data.error || `HTTP ${response.status}`);
      error.status = response.status;
      error.code = data.error || "";
      throw error;
    }
    return data;
  }

  function explainError(error, fallback) {
    if (error && error.status === 403) return "نشست یا مجوز امنیتی منقضی شده است؛ خارج شوید و دوباره وارد شوید.";
    if (error && error.code === "invalid_subscription") return "سرور اشتراک Push این دستگاه را نپذیرفت؛ برای تلاش مجدد روی همگام‌سازی بزنید.";
    if (error && error.code === "invalid_subscription_shape") return "مرورگر اطلاعات کامل اشتراک Push را ارائه نکرد؛ اشتراک را دوباره فعال کنید.";
    if (error && error.code === "invalid_subscription_keys") return "کلیدهای رمزنگاری اشتراک مرورگر ناقص یا نامعتبر هستند.";
    if (error && error.code === "subscription_conflict") return "این دستگاه به حساب دیگری متصل است؛ ابتدا از حساب قبلی خارج شوید.";
    if (error && error.message === "permission_not_granted") return "اجازه اعلان در مرورگر داده نشد.";
    if (error && error.message === "push_not_configured") return "تنظیمات Push سرور کامل نیست.";
    if (error && error.status) return `همگام‌سازی اعلان انجام نشد (HTTP ${error.status}). برای تلاش دوباره کلیک کنید.`;
    return fallback;
  }

  function renderPanel() {
    showStatus(panelMessage());
    updateButtons();
  }

  async function syncSubscription(subscription) {
    const serialized = subscription.toJSON();
    const payload = {
      endpoint: String(serialized.endpoint || subscription.endpoint || ""),
      keys: {
        p256dh: String(serialized.keys?.p256dh || ""),
        auth: String(serialized.keys?.auth || "")
      }
    };
    if (!payload.endpoint || !payload.keys.p256dh || !payload.keys.auth) {
      const error = new Error("invalid_subscription_shape");
      error.code = "invalid_subscription_shape";
      throw error;
    }
    await postJson("/pwa/subscriptions/", payload);
    currentSubscription = subscription;
    serverSynced = true;
    syncError = null;
    updateButtons();
  }

  async function start() {
    if (!("serviceWorker" in navigator)) {
      showStatus("این مرورگر از PWA پشتیبانی نمی‌کند.");
      if (!wasPromptDismissed()) {
        rememberPromptDismissed();
        setExpanded(true);
      }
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
      vapidPublicKey = config.enabled ? String(config.publicKey || "") : "";
    } catch (error) {
      vapidPublicKey = "";
      syncError = error;
    }

    try {
      registration = await navigator.serviceWorker.register("/service-worker.js", {
        scope: "/",
        updateViaCache: "none"
      });
      // Explicit update bypasses stale browser/CDN copies of the old receiver.
      try { await registration.update(); } catch (_) { /* active worker can still be used */ }
      registration = await navigator.serviceWorker.ready;
      currentSubscription = registration.pushManager
        ? await registration.pushManager.getSubscription()
        : null;

      if (currentSubscription && vapidPublicKey) {
        try {
          await syncSubscription(currentSubscription);
        } catch (error) {
          // Keep the real browser subscription; a temporary server error must
          // not turn a subscribed browser into a fake "not enabled" state.
          serverSynced = false;
          syncError = error;
        }
      } else {
        serverSynced = false;
      }
    } catch (error) {
      registration = null;
      currentSubscription = null;
      serverSynced = false;
      syncError = error;
    }

    updateButtons();
    showStatus(panelMessage());

    if (currentSubscription) {
      setExpanded(false);
      rememberPromptDismissed();
    } else if (!wasPromptDismissed()) {
      // Show the onboarding prompt once. Further appearances require a click
      // on the bell, not another page load or navigation.
      rememberPromptDismissed();
      setExpanded(true);
    } else {
      setExpanded(false);
    }
  }

  toggleButton.addEventListener("click", () => {
    const next = !expanded;
    rememberPromptDismissed();
    setExpanded(next);
    if (next) renderPanel();
  });

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    installPrompt = event;
    if (installButton) installButton.hidden = false;
    // Do not reopen the panel automatically on every page visit.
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
    }
  });

  if (enableButton) enableButton.addEventListener("click", async () => {
    enableButton.disabled = true;
    try {
      if (!registration || !vapidPublicKey) throw new Error("push_not_configured");

      let subscription = await registration.pushManager.getSubscription();
      if (!subscription) {
        let permission = Notification.permission;
        // Permission is requested only after an explicit user click, and only
        // while the browser permission is still in the default state.
        if (permission === "default") permission = await Notification.requestPermission();
        if (permission !== "granted") throw new Error("permission_not_granted");

        subscription = await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlBase64ToUint8Array(vapidPublicKey)
        });
      }

      currentSubscription = subscription;
      await syncSubscription(subscription);
      rememberPromptDismissed();
      renderPanel();
      showStatus("اعلان‌های این دستگاه با موفقیت فعال شد.");
      setExpanded(false);
    } catch (error) {
      currentSubscription = registration && registration.pushManager
        ? await registration.pushManager.getSubscription().catch(() => null)
        : currentSubscription;
      serverSynced = false;
      syncError = error;
      renderPanel();
      showStatus(explainError(error, "فعال‌سازی اعلان انجام نشد؛ اتصال و نشست کاربری را بررسی کنید."));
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
        await postJson("/pwa/subscriptions/delete/", { endpoint: subscription.endpoint });
        await subscription.unsubscribe();
      }

      currentSubscription = registration && registration.pushManager
        ? await registration.pushManager.getSubscription()
        : null;
      serverSynced = false;
      syncError = null;
      updateButtons();
      showStatus("اعلان‌های این دستگاه غیرفعال شد.");
      setExpanded(false);
      rememberPromptDismissed();
    } catch (error) {
      currentSubscription = registration && registration.pushManager
        ? await registration.pushManager.getSubscription().catch(() => null)
        : currentSubscription;
      serverSynced = false;
      syncError = error;
      updateButtons();
      showStatus(explainError(error, "غیرفعال‌سازی کامل نشد؛ اتصال را بررسی و دوباره تلاش کنید."));
      setExpanded(true);
    } finally {
      if (disableButton) disableButton.disabled = false;
    }
  });

  // The service worker broadcasts this after a real remote push is rendered.
  navigator.serviceWorker.addEventListener("message", (event) => {
    if (event.data?.type !== "HMB_PUSH_RECEIVED") return;
    root.dataset.lastPushReceived = String(Date.now());
    if (expanded) showStatus("اعلان جدید از سرور دریافت و برای نمایش سیستم‌عامل ثبت شد.");
    console.info("[HMB PWA] Remote push reached this browser", { title: event.data.title, tag: event.data.tag });
  });

  // Keep the panel state accurate if the user changes browser permissions
  // while this page remains open; no refresh is needed.
  document.addEventListener("visibilitychange", async () => {
    if (document.visibilityState !== "visible" || !registration || !registration.pushManager) return;
    try {
      const actual = await registration.pushManager.getSubscription();
      if (!actual && currentSubscription) {
        currentSubscription = null;
        serverSynced = false;
        updateButtons();
        if (expanded) renderPanel();
      } else if (actual && !currentSubscription) {
        currentSubscription = actual;
        serverSynced = false;
        updateButtons();
        if (expanded) renderPanel();
      }
    } catch (_) {
      // Do not surface transient browser API failures during ordinary navigation.
    }
  });

  start();
})();

/* HMB_PWA_DELIVERY_V4 */

/* HMB_PWA_DELIVERY_V4 */
