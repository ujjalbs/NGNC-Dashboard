/**
 * NGNC Task Manager - Service Worker
 * Enables PWA installation on Android and Windows
 * Caches application shell while keeping dynamic API requests live
 */

const CACHE_NAME = 'ngnc-tasks-pwa-v10';
const STATIC_ASSETS = [
    '/',
    '/index.html',
    '/style.css',
    '/script.js',
    '/manifest.json',
    '/icons/icon-192.png',
    '/icons/icon-512.png',
    '/icons/icon-maskable-192.png',
    '/icons/icon-maskable-512.png',
    '/icons/favicon.png'
];

// Install Event - Pre-cache core shell assets
self.addEventListener('install', (event) => {
    event.waitUntil(
        caches.open(CACHE_NAME).then((cache) => {
            return cache.addAll(STATIC_ASSETS).catch((err) => {
                console.warn('[SW] Cache pre-fill partial failure:', err);
            });
        }).then(() => self.skipWaiting())
    );
});

// Activate Event - Clean up obsolete caches
self.addEventListener('activate', (event) => {
    event.waitUntil(
        caches.keys().then((keys) => {
            return Promise.all(
                keys.map((key) => {
                    if (key !== CACHE_NAME) {
                        return caches.delete(key);
                    }
                })
            );
        }).then(() => self.clients.claim())
    );
});

// Fetch Event
self.addEventListener('fetch', (event) => {
    const req = event.request;
    const url = new URL(req.url);

    // Bypass non-GET requests (e.g. POST /api/...)
    if (req.method !== 'GET') {
        return;
    }

    // For API requests (/api/...), always use Network-First to guarantee real-time data
    if (url.pathname.startsWith('/api/') || url.pathname.includes('/heartbeat') || url.pathname.includes('/sse')) {
        event.respondWith(
            fetch(req).catch(() => {
                return new Response(JSON.stringify({ error: 'offline', message: 'You are currently offline. Please check your network.' }), {
                    headers: { 'Content-Type': 'application/json' }
                });
            })
        );
        return;
    }

    // For HTML / page navigations (including /whatsapp/), always use Network-First so deploys apply immediately
    if (req.mode === 'navigate' || url.pathname === '/whatsapp/' || url.pathname.endsWith('.html')) {
        event.respondWith(
            fetch(req).then((networkResponse) => {
                if (networkResponse && networkResponse.status === 200 && networkResponse.type === 'basic') {
                    const copy = networkResponse.clone();
                    caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
                }
                return networkResponse;
            }).catch(() => caches.match(req).then((r) => r || caches.match('/index.html') || caches.match('/')))
        );
        return;
    }

    // For static app shell and assets: Stale-While-Revalidate
    event.respondWith(
        caches.match(req).then((cachedResponse) => {
            const fetchPromise = fetch(req).then((networkResponse) => {
                if (networkResponse && networkResponse.status === 200 && networkResponse.type === 'basic') {
                    const responseToCache = networkResponse.clone();
                    caches.open(CACHE_NAME).then((cache) => {
                        cache.put(req, responseToCache);
                    });
                }
                return networkResponse;
            }).catch(() => {
                // If network fails and nothing in cache, return cached index.html for page navigation
                if (req.mode === 'navigate') {
                    return caches.match('/index.html') || caches.match('/');
                }
            });

            return cachedResponse || fetchPromise;
        })
    );
});
