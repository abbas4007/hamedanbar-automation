(() => {
  "use strict";

  // One listener per page, even if a base template accidentally includes it twice.
  if (window.__HMB_IN_APP_TOAST_V2__) return;
  window.__HMB_IN_APP_TOAST_V2__ = true;
  // Backward-compatible marker used by earlier diagnostics.
  window.__HMB_IN_APP_TOAST_V1__ = true;

  if (!("serviceWorker" in navigator)) return;

  const ROOT_ID = "hmb-inapp-toast-root";
  const ICON_URL = "/static/secretariat/pwa/icons/icon-192-v5.png";
  const MAX_VISIBLE = 3;
  const DEFAULT_DURATION = 8500;
  const seen = new Map();
  const active = new Map();
  const pendingMessages = new Map();
  const GLOBAL_SEEN_KEY = "hmb-inapp-toast-seen-v2";
  const MAX_PENDING_AGE = 2 * 60 * 1000;
  let root = null;

  function safeInternalPath(value) {
    if (typeof value !== "string" || !value.startsWith("/") || value.startsWith("//")) return "/";
    try {
      const parsed = new URL(value, window.location.origin);
      if (parsed.origin !== window.location.origin) return "/";
      return `${parsed.pathname}${parsed.search}${parsed.hash}`;
    } catch (_) {
      return "/";
    }
  }

  function getRoot() {
    if (root && root.isConnected) return root;
    root = document.getElementById(ROOT_ID);
    if (root) return root;

    root = document.createElement("section");
    root.id = ROOT_ID;
    root.className = "hmb-inapp-toast-root";
    root.setAttribute("aria-label", "اعلان‌های جدید سامانه ابلاغ");
    root.setAttribute("aria-live", "polite");
    root.setAttribute("aria-relevant", "additions text");
    root.setAttribute("aria-atomic", "false");
    root.dir = "rtl";
    root.lang = "fa";
    document.body.appendChild(root);
    return root;
  }

  function makeElement(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  function dismissToast(toast, immediate = false) {
    if (!toast || toast.dataset.dismissed === "1") return;
    toast.dataset.dismissed = "1";
    const tag = toast.dataset.tag;
    const item = active.get(tag);
    if (item?.timer) window.clearTimeout(item.timer);
    active.delete(tag);

    const remove = () => toast.remove();
    if (immediate || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      remove();
    } else {
      toast.classList.add("is-leaving");
      window.setTimeout(remove, 220);
    }
  }

  function startTimer(toast) {
    const tag = toast.dataset.tag;
    const item = active.get(tag);
    if (!item || toast.classList.contains("is-paused")) return;
    item.startedAt = Date.now();
    item.timer = window.setTimeout(() => dismissToast(toast), item.remaining);
  }

  function pauseTimer(toast) {
    const item = active.get(toast.dataset.tag);
    if (!item || toast.classList.contains("is-paused")) return;
    toast.classList.add("is-paused");
    if (item.timer) window.clearTimeout(item.timer);
    item.remaining = Math.max(1000, item.remaining - (Date.now() - item.startedAt));
  }

  function resumeTimer(toast) {
    const item = active.get(toast.dataset.tag);
    if (!item || !toast.classList.contains("is-paused")) return;
    toast.classList.remove("is-paused");
    startTimer(toast);
  }

  // Deduplicate across every open tab/window for the same browser profile.
  // localStorage is used only for short-lived toast IDs, never letter content.
  function claimGlobalTag(tag) {
    try {
      const now = Date.now();
      const raw = window.localStorage.getItem(GLOBAL_SEEN_KEY);
      const entries = raw ? JSON.parse(raw) : {};
      for (const [key, timestamp] of Object.entries(entries)) {
        if (!Number.isFinite(timestamp) || now - timestamp > 10 * 60 * 1000) {
          delete entries[key];
        }
      }
      if (entries[tag]) {
        window.localStorage.setItem(GLOBAL_SEEN_KEY, JSON.stringify(entries));
        return false;
      }
      entries[tag] = now;
      window.localStorage.setItem(GLOBAL_SEEN_KEY, JSON.stringify(entries));
      return true;
    } catch (_) {
      // Storage can be unavailable in privacy modes; keep page-local dedupe.
      return !seen.has(tag);
    }
  }

  function receiveOrQueue(message) {
    const tag = String(message.tag || `hmb-toast-${Date.now()}`).slice(0, 120);
    const receivedAt = Number(message.receivedAt) || Date.now();
    if (Date.now() - receivedAt > MAX_PENDING_AGE) {
      console.info("[HMB PWA] Ignored stale in-app push relay", { tag });
      return;
    }
    const normalized = { ...message, tag, receivedAt };
    if (document.visibilityState === "visible") {
      createToast(normalized);
    } else {
      pendingMessages.set(tag, normalized);
      console.info("[HMB PWA] Push relay queued until this page is visible", { tag });
    }
  }

  function flushPendingMessages() {
    if (document.visibilityState !== "visible" || !pendingMessages.size) return;
    const queued = [...pendingMessages.values()];
    pendingMessages.clear();
    for (const message of queued) receiveOrQueue(message);
  }

  function createToast(message) {
    const tag = String(message.tag || `hmb-toast-${Date.now()}`).slice(0, 120);
    const now = Date.now();
    for (const [seenTag, timestamp] of seen.entries()) {
      if (now - timestamp > 10 * 60 * 1000) seen.delete(seenTag);
    }
    if (seen.has(tag)) return;
    if (!claimGlobalTag(tag)) {
      seen.set(tag, now);
      return;
    }
    seen.set(tag, now);

    const container = getRoot();
    while (container.children.length >= MAX_VISIBLE) {
      dismissToast(container.firstElementChild, true);
    }

    const body = String(message.body || message.title || "رویداد جدیدی در کارتابل شما ثبت شد.")
      .replace(/\s+/g, " ")
      .trim()
      .slice(0, 150);
    const target = safeInternalPath(message.url);

    const card = makeElement("article", "hmb-inapp-toast");
    card.dataset.tag = tag;
    card.setAttribute("role", "status");
    card.setAttribute("dir", "rtl");
    card.setAttribute("lang", "fa");

    const brand = makeElement("div", "hmb-inapp-toast__brand");
    const brandIcon = makeElement("img", "hmb-inapp-toast__brand-mark");
    brandIcon.src = ICON_URL;
    brandIcon.alt = "";
    brandIcon.width = 25;
    brandIcon.height = 25;
    brand.appendChild(brandIcon);
    const brandText = makeElement("span", "", "کانون وکلای دادگستری استان همدان");
    const eyebrow = makeElement("span", "hmb-inapp-toast__eyebrow", "اعلان جدید سامانه ابلاغ");
    brandText.appendChild(eyebrow);
    brand.appendChild(brandText);

    const close = makeElement("button", "hmb-inapp-toast__close", "×");
    close.type = "button";
    close.setAttribute("aria-label", "بستن اعلان");
    close.addEventListener("click", () => dismissToast(card));

    const icon = makeElement("img", "hmb-inapp-toast__icon");
    icon.src = ICON_URL;
    icon.alt = "";
    icon.width = 38;
    icon.height = 38;

    const content = makeElement("div", "hmb-inapp-toast__content");
    const messageText = makeElement("p", "hmb-inapp-toast__message", body);
    const hint = makeElement("p", "hmb-inapp-toast__hint", "برای مشاهده جزئیات، وارد کارتابل شوید.");
    content.append(messageText, hint);

    const actionRow = makeElement("div", "hmb-inapp-toast__action-row");
    const action = makeElement("a", "hmb-inapp-toast__action", "مشاهده در سامانه");
    action.href = target;
    action.addEventListener("click", () => dismissToast(card, true));
    actionRow.appendChild(action);

    const progress = makeElement("div", "hmb-inapp-toast__progress");
    progress.setAttribute("aria-hidden", "true");

    card.append(brand, close, icon, content, actionRow, progress);
    card.addEventListener("mouseenter", () => pauseTimer(card));
    card.addEventListener("mouseleave", () => resumeTimer(card));
    card.addEventListener("focusin", () => pauseTimer(card));
    card.addEventListener("focusout", () => resumeTimer(card));

    container.appendChild(card);
    active.set(tag, { timer: null, startedAt: 0, remaining: DEFAULT_DURATION });
    startTimer(card);
  }

  function onServiceWorkerMessage(event) {
    const data = event.data;
    if (!data || data.type !== "HMB_PUSH_RECEIVED") return;
    console.info("[HMB PWA] Page received push relay", {
      tag: data.tag || null,
      visible: document.visibilityState === "visible",
      hasBody: Boolean(data.body)
    });
    // Native Push remains visible for userVisibleOnly policies; this is its
    // richer in-page companion. Hidden tabs queue briefly instead of dropping.
    receiveOrQueue(data);
  }

  navigator.serviceWorker.addEventListener("message", onServiceWorkerMessage);
  document.addEventListener("visibilitychange", flushPendingMessages);
  window.addEventListener("pageshow", flushPendingMessages);
  console.info("[HMB PWA] In-app toast listener ready", "bridge-v2");
})();
