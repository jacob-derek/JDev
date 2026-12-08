const SHELL_CACHE = 'jdev-reader-shell-v1';
const CONTENT_CACHE = 'jdev-reader-content-v1';
const SHELL = [
  '/engineering-study/reader/',
  '/engineering-study/reader/index.html',
  '/engineering-study/reader/reader.css',
  '/engineering-study/reader/app.js',
  '/engineering-study/reader/markdown.js',
  '/engineering-study/reader/chapters.json',
  '/engineering-study/reader/manifest.webmanifest'
];
self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(SHELL_CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((key) => ![SHELL_CACHE, CONTENT_CACHE].includes(key)).map((key) => caches.delete(key)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET' || new URL(request.url).origin !== self.location.origin) return;
  event.respondWith((async () => {
    const cache = await caches.open(request.url.includes('/engineering-study/') ? CONTENT_CACHE : SHELL_CACHE);
    const cached = await cache.match(request);
    if (cached) return cached;
    try {
      const response = await fetch(request);
      if (response.ok && (request.url.includes('/engineering-study/') || request.url.includes('/reader/'))) cache.put(request, response.clone());
      return response;
    } catch (error) {
      const fallback = await caches.match('/engineering-study/reader/index.html');
      if (fallback) return fallback;
      throw error;
    }
  })());
});
