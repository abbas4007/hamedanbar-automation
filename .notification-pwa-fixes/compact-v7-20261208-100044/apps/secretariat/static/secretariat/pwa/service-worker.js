/* Hamedan Bar PWA service worker - visible Web Push receiver v4.
 * No page/API/cache storage is used: private letters and attachments stay online-only.
 */
const HMB_SW_VERSION = "2026-12-08-brand-v5";
const HMB_NOTIFICATION_ICON = "/static/secretariat/pwa/icons/icon-192-v5.png";
const HMB_NOTIFICATION_BADGE = "/static/secretariat/pwa/icons/badge-96-v5.png";
const HMB_NOTIFICATION_IMAGE = "/static/secretariat/pwa/notification-banner-v5.png";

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
  const eventTitle = String(payload.title || "رویداد جدید در کارتابل").trim().slice(0, 82);
  const title = `سامانه ابلاغ | ${eventTitle || "رویداد جدید"}`.slice(0, 100);
  const body = String(
    payload.body || "یک رویداد جدید در کارتابل شما ثبت شده است. برای مشاهده، اعلان را باز کنید."
  ).trim().slice(0, 180);
  const target = safeNotificationUrl(payload.url);
  const tag = String(payload.tag || `hmb-${Date.now()}`).slice(0, 120);
  const icon = new URL(HMB_NOTIFICATION_ICON, self.location.origin).href;
  const badge = new URL(HMB_NOTIFICATION_BADGE, self.location.origin).href;
  const image = new URL(HMB_NOTIFICATION_IMAGE, self.location.origin).href;

  const options = {
    body,
    icon,
    badge,
    image,
    tag,
    renotify: true,
    requireInteraction: true,
    silent: false,
    dir: "rtl",
    lang: "fa",
    timestamp: Number(payload.timestamp) || Date.now(),
    data: { url: target, tag },
    // Android supports vibration; desktop platforms safely ignore it.
    vibrate: [120, 60, 120],
    // Native action buttons are rendered only on platforms that support them.
    actions: [{ action: "open", title: "مشاهده ابلاغ" }]
  };

  await self.registration.showNotification(title, options);
  console.info("[HMB PWA] Branded notification displayed", { title, tag });

  const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  for (const client of windows) {
    client.postMessage({ type: "HMB_PUSH_RECEIVED", title, body, tag, url: target });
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
