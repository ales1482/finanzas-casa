// Service worker mínimo: permite instalar la app en el celular. No guarda datos sin conexión.
self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => self.clients.claim());
self.addEventListener('fetch', () => {});
