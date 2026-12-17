/* Hamedan Bar PWA service worker - visible Web Push receiver v4.
 * No page/API/cache storage is used: private letters and attachments stay online-only.
 */
const HMB_SW_VERSION = "2026-12-08-push-v4";
const HMB_NOTIFICATION_ICON = "/static/secretariat/pwa/icons/icon-192.png";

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
  const title = String(payload.title || "اعلان جدید از سامانه ابلاغ").trim().slice(0, 100);
  const body = String(payload.body || "یک رویداد جدید در کارتابل شما ثبت شده است.").trim().slice(0, 180);
  const target = safeNotificationUrl(payload.url);
  const tag = String(payload.tag || `hmb-${Date.now()}`).slice(0, 120);

  const options = {
    body,
    icon: HMB_NOTIFICATION_ICON,
    badge: HMB_NOTIFICATION_ICON,
    tag,
    renotify: true,
    requireInteraction: true,
    silent: false,
    dir: "rtl",
    lang: "fa",
    timestamp: Date.now(),
    data: { url: target, tag },
    vibrate: [180, 90, 180]
  };

  // A push event must result in a user-visible notification. Do not silently
  // acknowledge or discard a push, including when the page is in foreground.
  await self.registration.showNotification(title, options);
  console.info("[HMB PWA] Visible notification displayed", { title, tag });

  const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  for (const client of windows) {
    client.postMessage({ type: "HMB_PUSH_RECEIVED", title, tag, url: target });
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
      await self.registration.showNotification(
        String(payload.title || "اعلان جدید از سامانه ابلاغ").slice(0, 100),
        { body: String(payload.body || "یک رویداد جدید در کارتابل شما ثبت شده است.").slice(0, 180) }
      );
    })
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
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
