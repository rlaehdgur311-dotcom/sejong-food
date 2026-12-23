// 인터넷이 끊기면 마지막으로 본 화면과 예보를 보여 준다
const C='wx-1';
self.addEventListener('install',e=>e.waitUntil(caches.open(C).then(c=>c.addAll(['./','manifest.webmanifest','icon-192.png'])).then(()=>self.skipWaiting())));
self.addEventListener('activate',e=>e.waitUntil(clients.claim()));
self.addEventListener('fetch',e=>{
  const u=new URL(e.request.url);
  if(e.request.method!=='GET'||(u.origin!==location.origin&&u.hostname!=='raw.githubusercontent.com'))return;
  const key=u.origin+u.pathname;
  e.respondWith(fetch(e.request).then(r=>{if(r.ok){const k=r.clone();caches.open(C).then(c=>c.put(key,k))}return r}).catch(()=>caches.match(key).then(r=>r||Response.error())));
});
