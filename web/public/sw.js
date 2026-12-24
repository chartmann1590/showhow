// App shell cache plus push. API responses and recordings are private, so they are never cached.
const CACHE = 'showhow-shell-v1'

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(['/', '/icon.svg'])).then(() => self.skipWaiting()))
})

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  )
})

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url)
  if (e.request.method !== 'GET' || url.origin !== location.origin || url.pathname.startsWith('/api/')) return
  if (e.request.mode === 'navigate') {
    // Always prefer the network so a new release shows up at once.
    e.respondWith(
      fetch(e.request)
        .then((r) => {
          if (r.ok) { const copy = r.clone(); e.waitUntil(caches.open(CACHE).then((c) => c.put('/', copy))) }
          return r
        })
        .catch(() => caches.match('/')),
    )
  } else if (url.pathname.startsWith('/assets/')) {
    e.respondWith(
      caches.match(e.request).then((hit) => hit || fetch(e.request).then((r) => {
        if (r.ok) { const copy = r.clone(); e.waitUntil(caches.open(CACHE).then((c) => c.put(e.request, copy))) }
        return r
      })),
    )
  }
})

self.addEventListener('push', (e) => {
  const d = e.data ? e.data.json() : { title: 'Showhow', body: '' }
  e.waitUntil(self.registration.showNotification(d.title, {
    body: d.body, tag: d.tag, icon: '/icon-192.png', badge: '/badge.png', data: { url: d.url || '/' },
  }))
})

self.addEventListener('notificationclick', (e) => {
  e.notification.close()
  const url = new URL(e.notification.data.url, location.origin).href
  e.waitUntil(self.clients.matchAll({ type: 'window' }).then((list) => {
    const open = list.find((c) => c.url === url)
    if (open) return open.focus()
    return self.clients.openWindow(url)
  }))
})
