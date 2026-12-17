/* Hamedan Bar PWA service worker - visible Web Push receiver v4.
 * No page/API/cache storage is used: private letters and attachments stay online-only.
 */
const HMB_SW_VERSION = "2026-12-08-in-app-toast-bridge-v2";
const HMB_NOTIFICATION_ICON = "/static/secretariat/pwa/icons/icon-192-v5.png";
const HMB_NOTIFICATION_BADGE = "/static/secretariat/pwa/icons/badge-96-v5.png";

self.addEventListener("install", (event) => {
  console.info("[HMB PWA] Installing service worker", HMB_SW_VERSION);
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    await self.clients.claim();
    console.info("[HMB PWA] Service worker activated", HMB_SW_VERSION);
  })());
});

function safeNotificationUrl(value) {
  if (typeof value !== "string" || !value.startsWith("/") || value.startsWith("//")) {
    return "/";
  }
  try {
    const parsed = new URL(value, self.location.origin);
    return parsed.origin === self.location.origin ? `${parsed.pathname}${parsed.search}${parsed.hash}` : "/";
  } catch (_) {
    return "/";
  }
}

function readPushPayload(event) {
  if (!event.data) return {};
  try {
    const parsed = event.data.json();
    return parsed && typeof parsed === "object" ? parsed : { body: String(parsed || "") };
  } catch (_) {
    try {
      const raw = event.data.text();
      try {
        const parsed = JSON.parse(raw);
        return parsed && typeof parsed === "object" ? parsed : { body: raw };
      } catch (_) {
        return { body: raw };
      }
    } catch (error) {
      console.warn("[HMB PWA] Push payload could not be read", error);
      return {};
    }
  }
}

async function displayPushNotification(payload) {
  // Keep the content concise. The operating system controls toast dimensions,
  // native font and text alignment; the web notification API exposes no CSS.
  const title = "سامانه ابلاغ کانون";
  const body = String(
    payload.title || payload.body || "رویداد جدیدی در کارتابل شما ثبت شد."
  ).replace(/\s+/g, " ").trim().slice(0, 76);
  const target = safeNotificationUrl(payload.url);
  const tag = String(payload.tag || `hmb-${Date.now()}`).slice(0, 120);

  await self.registration.showNotification(title, {
    body,
    icon: HMB_NOTIFICATION_ICON,
    badge: HMB_NOTIFICATION_BADGE,
    tag,
    renotify: false,
    requireInteraction: false,
    silent: false,
    dir: "rtl",
    lang: "fa-IR",
    timestamp: Number(payload.timestamp) || Date.now(),
    data: { url: target, tag }
  });

  console.info("[HMB PWA] Compact notification displayed", { tag });
  // HMB_IN_APP_TOAST_BRIDGE_V2: relay to all same-origin windows; each page handles visibility.
  const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  const pageMessage = { type: "HMB_PUSH_RECEIVED", title, body, tag, url: target, receivedAt: Date.now() };
  console.info("[HMB PWA] Relaying push to page clients", { windowCount: windows.length, tag });
  for (const client of windows) {
    try {
      client.postMessage(pageMessage);
    } catch (error) {
      console.warn("[HMB PWA] Could not relay push to a page client", error);
    }
  }
}

self.addEventListener("push", (event) => {
  console.info("[HMB PWA] Push event received", HMB_SW_VERSION);
  const payload = readPushPayload(event);
  event.waitUntil(
    displayPushNotification(payload).catch(async (error) => {
      console.error("[HMB PWA] showNotification failed", error);
      // Retry with the smallest broadly-supported option set. This still keeps
      // the push visible if an optional icon/badge/action option is rejected.
      const fallbackTag = String(payload.tag || `hmb-${Date.now()}`).slice(0, 120);
      const fallbackTitle = `سامانه ابلاغ | ${String(payload.title || "رویداد جدید").slice(0, 82)}`.slice(0, 100);
      await self.registration.showNotification(fallbackTitle, {
        body: String(payload.body || "یک رویداد جدید در کارتابل شما ثبت شده است.").slice(0, 180),
        icon: new URL(HMB_NOTIFICATION_ICON, self.location.origin).href,
        badge: new URL(HMB_NOTIFICATION_BADGE, self.location.origin).href,
        tag: fallbackTag,
        dir: "rtl",
        lang: "fa",
        data: { url: safeNotificationUrl(payload.url), tag: fallbackTag }
      });
      console.info("[HMB PWA] Branded fallback notification displayed", { tag: fallbackTag });
    })
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  if (event.action === "dismiss") return;
  const target = safeNotificationUrl(event.notification?.data?.url);
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const client of windows) {
      if ("focus" in client) {
        try {
          await client.navigate(target);
          return await client.focus();
        } catch (error) {
          console.warn("[HMB PWA] Could not focus existing window", error);
        }
      }
    }
    if (self.clients.openWindow) return self.clients.openWindow(new URL(target, self.location.origin).href);
  })());
});

self.addEventListener("message", (event) => {
  if (event.data?.type === "HMB_PWA_GET_VERSION") {
    event.ports?.[0]?.postMessage({ version: HMB_SW_VERSION });
  }
  if (event.data?.type === "HMB_PWA_SKIP_WAITING") {
    self.skipWaiting();
  }
});
