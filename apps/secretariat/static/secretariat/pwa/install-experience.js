(() => {
  "use strict";

  if (window.__HMB_INSTALL_EXPERIENCE_V2__) return;
  window.__HMB_INSTALL_EXPERIENCE_V2__ = true;

  const dialog = document.querySelector("[data-hmb-install-dialog]");
  const action = dialog?.querySelector("[data-install-action]");
  const help = dialog?.querySelector("[data-install-help]");
  const helpTitle = help?.querySelector("[data-install-help-title]");
  const helpList = help?.querySelector("[data-install-help-steps]");
  const helpNote = help?.querySelector("[data-install-note]");
  const reopen = document.querySelector("[data-install-reopen]");
  const quietPeriod = 14 * 24 * 60 * 60 * 1000;
  const shownKey = "hmb-install-onboarding-shown-v2";
  const installedKey = "hmb-install-installed-v2";

  const userAgent = navigator.userAgent || "";
  const isIOS =
    /iPad|iPhone|iPod/i.test(userAgent) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const isAndroid = /Android/i.test(userAgent);
  const isSamsung = /SamsungBrowser/i.test(userAgent);
  const isEdge = /EdgA?|EdgiOS/i.test(userAgent);
  const isChrome = /Chrome|CriOS|Chromium/i.test(userAgent);
  const supportsNavigatorInstall = typeof navigator.install === "function";

  let deferredPrompt = null;
  let navigatorInstallFailed = false;

  function displayModeMatches(mode) {
    try {
      return Boolean(window.matchMedia && window.matchMedia("(display-mode: " + mode + ")").matches);
    } catch (_) {
      return false;
    }
  }

  function isStandalone() {
    return (
      displayModeMatches("standalone") ||
      displayModeMatches("fullscreen") ||
      navigator.standalone === true
    );
  }

  function wasInstalledHere() {
    try {
      return window.localStorage.getItem(installedKey) === "1";
    } catch (_) {
      return false;
    }
  }

  function isInstalled() {
    return isStandalone() || wasInstalledHere();
  }

  function wasShownRecently() {
    try {
      const shownAt = Number(window.localStorage.getItem(shownKey) || 0);
      return shownAt > 0 && Date.now() - shownAt < quietPeriod;
    } catch (_) {
      return false;
    }
  }

  function rememberShown() {
    try {
      window.localStorage.setItem(shownKey, String(Date.now()));
    } catch (_) {
      // The dialog remains usable when browser storage is unavailable.
    }
  }

  function rememberInstalled() {
    try {
      window.localStorage.setItem(installedKey, "1");
    } catch (_) {
      // Display-mode detection still covers launches from the installed app.
    }
  }

  function manualGuide() {
    if (isIOS) {
      return {
        title: "افزودن به صفحه اصلی در آیفون",
        steps: [
          "صفحه سامانه را در مرورگر Safari باز کنید.",
          "دکمه «اشتراک‌گذاری» (Share) را لمس کنید.",
          "«افزودن به صفحه اصلی» (Add to Home Screen) و سپس «افزودن» (Add) را بزنید."
        ],
        note: "پس از افزودن، نشان سامانه در صفحه اصلی آیفون قرار می‌گیرد."
      };
    }

    if (isAndroid && isSamsung) {
      return {
        title: "نصب سامانه در Samsung Internet",
        steps: [
          "منوی مرورگر را باز کنید.",
          "گزینه «Add page to» یا «افزودن صفحه به» را انتخاب کنید.",
          "«Home screen» را بزنید و افزودن را تأیید کنید."
        ],
        note: "در Chrome اندروید نیز می‌توانید از منوی سه‌نقطه گزینه Install app یا Add to Home screen را انتخاب کنید."
      };
    }

    if (isAndroid) {
      return {
        title: "نصب سامانه در Android",
        steps: [
          "منوی سه‌نقطه Chrome را در بالای صفحه باز کنید.",
          "گزینه «Install app» یا «Add to Home screen» را انتخاب کنید.",
          "در پنجره مرورگر، «Install» یا «افزودن» را تأیید کنید."
        ],
        note: "اگر گزینه نصب دیده نمی‌شود، صفحه را در Chrome اصلی باز کنید و پس از کمی استفاده دوباره امتحان کنید."
      };
    }

    if (isEdge) {
      return {
        title: "نصب سامانه در Microsoft Edge",
        steps: [
          "منوی سه‌نقطه مرورگر را باز کنید.",
          "وارد بخش «Apps» شوید.",
          "گزینه «Install this site as an app» را انتخاب و نصب را تأیید کنید."
        ],
        note: "پس از نصب، سامانه مانند یک برنامه مستقل از منوی برنامه‌ها اجرا می‌شود."
      };
    }

    if (isChrome) {
      return {
        title: "افزودن سامانه در Google Chrome",
        steps: [
          "در نوار نشانی، آیکون نصب را انتخاب کنید؛ اگر آن را نمی‌بینید، منوی سه‌نقطه را باز کنید.",
          "گزینه «Install page as app» یا «نصب صفحه به‌عنوان برنامه» را بزنید.",
          "در پنجره مرورگر، نصب را تأیید کنید."
        ],
        note: "در بعضی نسخه‌ها گزینه نصب پس از آماده‌شدن شرایط نصب در منوی مرورگر ظاهر می‌شود."
      };
    }

    return {
      title: "نصب سامانه روی دستگاه",
      steps: [
        "برای نصب، صفحه را در Google Chrome یا Microsoft Edge باز کنید.",
        "منوی مرورگر را باز کنید و گزینه «Install app» یا «Add to Home screen» را انتخاب کنید.",
        "درخواست نصب مرورگر را تأیید کنید."
      ],
      note: "در بعضی مرورگرها امکان نصب برنامه وب وجود ندارد؛ در این حالت می‌توانید سامانه را مانند یک وب‌سایت استفاده کنید."
    };
  }

  function hasNativeInstall() {
    return !navigatorInstallFailed && (supportsNavigatorInstall || Boolean(deferredPrompt));
  }

  function renderManualGuide() {
    if (!help) return;
    const guide = manualGuide();

    if (helpTitle) helpTitle.textContent = guide.title;
    if (helpList) {
      helpList.replaceChildren();
      guide.steps.forEach((step) => {
        const item = document.createElement("li");
        item.textContent = step;
        helpList.appendChild(item);
      });
    }
    if (helpNote) helpNote.textContent = guide.note;
  }

  function render() {
    const nativeInstallAvailable = hasNativeInstall();

    if (action) action.hidden = !nativeInstallAvailable;
    if (help) {
      help.hidden = nativeInstallAvailable;
      if (!nativeInstallAvailable) renderManualGuide();
    }
    if (reopen) reopen.hidden = isInstalled();
  }

  function open(force = false) {
    if (!dialog || isInstalled() || (!force && wasShownRecently())) return;
    render();
    if (!dialog.open) dialog.showModal();
    rememberShown();
  }

  function close() {
    if (dialog?.open) dialog.close();
  }

  dialog?.querySelectorAll("[data-install-dismiss]").forEach((button) => {
    button.addEventListener("click", close);
  });
  dialog?.addEventListener("close", rememberShown);

  reopen?.addEventListener("click", () => open(true));

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferredPrompt = event;
    render();

    if (!dialog?.open && !wasShownRecently()) open();
  });

  window.addEventListener("appinstalled", () => {
    deferredPrompt = null;
    rememberInstalled();
    render();
    close();
  });

  action?.addEventListener("click", async () => {
    try {
      if (supportsNavigatorInstall && !navigatorInstallFailed) {
        // Keep this call inside the real click handler to preserve user activation.
        const installation = navigator.install();
        await installation;
        rememberInstalled();
        render();
        close();
        return;
      }

      if (!deferredPrompt) {
        render();
        return;
      }

      // beforeinstallprompt is single-use: clear it before awaiting the result.
      const promptEvent = deferredPrompt;
      deferredPrompt = null;
      const promptResult = promptEvent.prompt();
      await promptResult;
      const choice = await promptEvent.userChoice;

      if (choice?.outcome === "accepted") {
        rememberInstalled();
        close();
      }
      render();
    } catch (error) {
      navigatorInstallFailed = true;
      render();
      if (error?.name !== "AbortError") {
        console.warn("[HMB PWA] Install failed; showing browser instructions", error);
      }
    }
  });

  // Register the root-scoped worker on public login pages too, not only after
  // authentication. Existing authenticated PWA code can reuse this registration.
  if (window.isSecureContext && "serviceWorker" in navigator) {
    navigator.serviceWorker.register("/service-worker.js", {
      scope: "/",
      updateViaCache: "none"
    }).catch((error) => {
      console.info("[HMB PWA] Service worker registration unavailable", error);
    });
  }

  if (!isInstalled()) {
    if (reopen) reopen.hidden = false;
    render();
    window.setTimeout(() => open(false), 900);
  } else {
    if (reopen) reopen.hidden = true;
  }

  const historyNav = document.querySelector("[data-hmb-history-nav]");
  if (historyNav) {
    const back = historyNav.querySelector("[data-history-back]");
    const forward = historyNav.querySelector("[data-history-forward]");

    function hasSameOriginReferrer() {
      try {
        return Boolean(document.referrer) && new URL(document.referrer).origin === location.origin;
      } catch (_) {
        return false;
      }
    }

    function updateHistoryButtons() {
      const navigation = window.navigation;
      if (back) {
        back.disabled = navigation && typeof navigation.canGoBack === "boolean"
          ? !navigation.canGoBack
          : !hasSameOriginReferrer();
      }
      if (forward) {
        forward.disabled = navigation && typeof navigation.canGoForward === "boolean"
          ? !navigation.canGoForward
          : false;
      }
    }

    back?.addEventListener("click", () => {
      const navigation = window.navigation;
      if (navigation?.canGoBack) navigation.back();
      else if (hasSameOriginReferrer()) history.back();
      else location.assign("/");
    });

    forward?.addEventListener("click", () => {
      const navigation = window.navigation;
      if (navigation?.canGoForward) navigation.forward();
      else history.forward();
    });

    window.addEventListener("pageshow", updateHistoryButtons);
    window.addEventListener("popstate", updateHistoryButtons);
    window.navigation?.addEventListener?.("navigate", updateHistoryButtons);
    updateHistoryButtons();
  }
})();
