(() => {
  "use strict";
  if (window.__HMB_INSTALL_EXPERIENCE_V7__) return;
  window.__HMB_INSTALL_EXPERIENCE_V7__ = true;

  const panel = document.querySelector("[data-hmb-install-dialog]");
  const installButton = panel?.querySelector("[data-install-action]");
  const helpTitle = panel?.querySelector("[data-install-help-title]");
  const helpList = panel?.querySelector("[data-install-help-steps]");
  const helpNote = panel?.querySelector("[data-install-note]");
  const reopen = document.querySelector("[data-install-reopen]");
  const shownKey = "hmb-install-onboarding-shown-v7";
  const installedKey = "hmb-install-installed-v6";
  const quietPeriod = 30 * 24 * 60 * 60 * 1000;

  const ua = navigator.userAgent || "";
  const ios = /iPad|iPhone|iPod/i.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const android = /Android/i.test(ua);
  const samsung = /SamsungBrowser/i.test(ua);
  const edge = /EdgA?|EdgiOS/i.test(ua);
  const chrome = /Chrome|CriOS|Chromium/i.test(ua);
  let deferredPrompt = null;
  let isOpen = false;
  let lastFocusedElement = null;

  function installed() {
    // Do not infer installation from display-mode: mobile browsers/WebViews
    // can report standalone-like modes even when the site is not installed.
    try {
      return localStorage.getItem(installedKey) === "1";
    } catch (_) {
      return false;
    }
  }
  function shownRecently() {
    try {
      const t = Number(localStorage.getItem(shownKey) || 0);
      return t > 0 && Date.now() - t < quietPeriod;
    } catch (_) { return false; }
  }

  function rememberShown() {
    try { localStorage.setItem(shownKey, String(Date.now())); } catch (_) {}
  }

  function guide() {
    if (ios) return {
      title: "افزودن به صفحه اصلی در آیفون",
      steps: ["این صفحه را در مرورگر Safari باز کنید.", "دکمه اشتراک‌گذاری (Share) را لمس کنید.", "گزینه Add to Home Screen یا «افزودن به صفحه اصلی» را بزنید و افزودن را تأیید کنید."],
      note: "در مرورگرهای داخل برنامه‌ها ممکن است این گزینه وجود نداشته باشد؛ صفحه را در Safari باز کنید."
    };
    if (android && samsung) return {
      title: "افزودن سامانه در Samsung Internet",
      steps: ["منوی مرورگر را باز کنید.", "گزینه Add page to را انتخاب کنید.", "Home screen را بزنید و افزودن را تأیید کنید."],
      note: "در Chrome اندروید نیز از منوی سه‌نقطه گزینه Install app یا Add to Home screen را انتخاب کنید."
    };
    if (android) return {
      title: "افزودن سامانه در Android",
      steps: ["منوی سه‌نقطه Chrome را باز کنید.", "گزینه Install app یا Add to Home screen را انتخاب کنید.", "درخواست افزودن را تأیید کنید."],
      note: "اگر از مرورگر داخل یک برنامه استفاده می‌کنید، صفحه را با گزینه Open in Chrome باز کنید."
    };
    if (edge) return {
      title: "نصب سامانه در Microsoft Edge",
      steps: ["منوی سه‌نقطه مرورگر را باز کنید.", "وارد بخش Apps شوید.", "Install this site as an app را انتخاب و تأیید کنید."],
      note: "سامانه پس از نصب مانند یک برنامه مستقل اجرا می‌شود."
    };
    if (chrome) return {
      title: "نصب سامانه در Google Chrome",
      steps: ["منوی سه‌نقطه مرورگر را باز کنید.", "گزینه Install page as app یا نصب برنامه را انتخاب کنید.", "درخواست نصب را تأیید کنید."],
      note: "در برخی نسخه‌ها آیکون نصب در نوار نشانی نمایش داده می‌شود."
    };
    return {
      title: "افزودن سامانه به صفحه اصلی",
      steps: ["صفحه را در Chrome یا Edge باز کنید.", "منوی مرورگر را باز کنید.", "Install app یا Add to Home screen را انتخاب کنید."],
      note: "در آیفون، صفحه را در Safari باز کنید و از Share گزینه Add to Home Screen را بزنید."
    };
  }

  function render() {
    if (!panel) return;
    const g = guide();
    if (helpTitle) helpTitle.textContent = deferredPrompt ? "آماده نصب روی دستگاه شما" : g.title;
    if (helpList) {
      helpList.replaceChildren();
      (deferredPrompt ? ["دکمه «نصب اپلیکیشن» را بزنید.", "در پنجره مرورگر، نصب را تأیید کنید."] : g.steps).forEach((text) => {
        const li = document.createElement("li");
        li.textContent = text;
        helpList.appendChild(li);
      });
    }
    if (helpNote) helpNote.textContent = deferredPrompt
      ? "نصب از طریق پنجره رسمی مرورگر انجام می‌شود."
      : g.note;
    if (installButton) installButton.hidden = !deferredPrompt;
    if (reopen) reopen.hidden = installed();
  }

  function open(force) {
    if (!panel || installed() || (!force && shownRecently())) return;
    render();
    lastFocusedElement = document.activeElement;
    panel.hidden = false;
    panel.style.display = "grid";
    panel.setAttribute("aria-hidden", "false");
    isOpen = true;
    document.body.classList.add("hmb-install-open");
    rememberShown();
    panel.querySelector("[data-install-dismiss]")?.focus({ preventScroll: true });
  }

  function close() {
    if (!panel) return;
    panel.hidden = true;
    panel.style.display = "none";
    panel.setAttribute("aria-hidden", "true");
    isOpen = false;
    document.body.classList.remove("hmb-install-open");
    rememberShown();
    if (lastFocusedElement && lastFocusedElement !== document.body &&
        !panel.contains(lastFocusedElement) && lastFocusedElement.isConnected) {
      lastFocusedElement.focus({ preventScroll: true });
    }
  }

  // Delegate dismissal so clicks on the close icon/SVG are handled too.
  panel?.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (target?.closest("[data-install-dismiss]")) {
      event.preventDefault();
      close();
      return;
    }
    if (event.target === panel) close();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && isOpen) close();
  });
  reopen?.addEventListener("click", () => open(true));

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferredPrompt = event;
    render();
    if (!isOpen && !shownRecently()) open(false);
  });

  window.addEventListener("appinstalled", () => {
    deferredPrompt = null;
    try { localStorage.setItem(installedKey, "1"); } catch (_) {}
    close();
    if (reopen) reopen.hidden = true;
  });

  installButton?.addEventListener("click", async () => {
    if (!deferredPrompt) return;
    const prompt = deferredPrompt;
    deferredPrompt = null;
    try {
      await prompt.prompt();
      const choice = await prompt.userChoice;
      if (choice?.outcome === "accepted") {
        try { localStorage.setItem(installedKey, "1"); } catch (_) {}
        close();
      } else {
        render();
      }
    } catch (error) {
      console.warn("[HMB PWA] Native installation prompt failed", error);
      render();
    }
  });

  if (window.isSecureContext && "serviceWorker" in navigator) {
    navigator.serviceWorker.register("/service-worker.js", { scope: "/", updateViaCache: "none" })
      .catch((error) => console.warn("[HMB PWA] Service worker registration failed", error));
  }

  function openOnboardingWhenReady() {
    if (!panel) return;

    if (installed() || shownRecently()) {
      panel.hidden = true;
      panel.style.display = "none";
      panel.setAttribute("aria-hidden", "true");
      render();
      if (reopen) reopen.hidden = installed();
      return;
    }

    open(false);
    if (reopen) reopen.hidden = false;
  }

  // The shared panel is present before this deferred script executes.
  // Open immediately and retry once after load for mobile WebViews/restoration.
  openOnboardingWhenReady();
  if (document.readyState !== "complete") {
    window.addEventListener("load", () => {
      if (!isOpen && panel?.hidden && !installed() && !shownRecently()) {
        open(false);
      }
    }, { once: true });
  }

  const nav = document.querySelector("[data-hmb-history-nav]");
  if (nav) {
    const back = nav.querySelector("[data-history-back]");
    const forward = nav.querySelector("[data-history-forward]");
    const sameOriginReferrer = () => {
      try { return !!document.referrer && new URL(document.referrer).origin === location.origin; }
      catch (_) { return false; }
    };
    const update = () => {
      const n = window.navigation;
      if (back) back.disabled = n && typeof n.canGoBack === "boolean" ? !n.canGoBack : !sameOriginReferrer();
      if (forward) forward.disabled = n && typeof n.canGoForward === "boolean" ? !n.canGoForward : false;
    };
    back?.addEventListener("click", () => {
      const n = window.navigation;
      if (n?.canGoBack) n.back();
      else if (sameOriginReferrer()) history.back();
      else location.assign("/");
    });
    forward?.addEventListener("click", () => {
      const n = window.navigation;
      if (n?.canGoForward) n.forward();
      else history.forward();
    });
    window.addEventListener("pageshow", update);
    window.addEventListener("popstate", update);
    window.navigation?.addEventListener?.("navigate", update);
    update();
  }
})();
