/* Hamedan Bar PWA service worker.
 * Deliberately does not cache requests or pages: authenticated letters,
 * inbox pages, API responses and private attachments must never be cached.
 */
self.addEventListener("install", (event) => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("push", (event) => {
  let payload = {};
  try {
    payload = event.data ? event.data.json() : {};
  } catch (_) {
    payload = { body: "یک اعلان جدید در سامانه ثبت شده است." };
  }
  const title = String(payload.title || "اعلان جدید").slice(0, 100);
  const body = String(payload.body || "برای مشاهده امن جزئیات، وارد سامانه شوید.").slice(0, 180);
  const target = typeof payload.url === "string" && payload.url.startsWith("/") && !payload.url.startsWith("//")
    ? payload.url
    : "/";
  event.waitUntil(self.registration.showNotification(title, {
    body,
    icon: "/static/secretariat/pwa/icons/icon-192-v2.png",
    badge: "/static/secretariat/pwa/icons/icon-192-v2.png",
    tag: String(payload.tag || "hmdbareblagh-notification"),
    renotify: false,
    data: { url: target }
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = event.notification && event.notification.data && event.notification.data.url;
  const url = typeof target === "string" && target.startsWith("/") && !target.startsWith("//") ? target : "/";
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const client of windows) {
      if ("focus" in client) {
        try {
          await client.navigate(url);
          return await client.focus();
        } catch (_) {
          // Fall through and open a fresh same-origin window below.
        }
      }
    }
    if (self.clients.openWindow) return self.clients.openWindow(url);
  })());
});

/* HMB_PWA_UX_ICON_V2: refreshed icon and service worker revision */
