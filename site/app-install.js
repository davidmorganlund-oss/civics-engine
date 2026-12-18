/* {{SITE}}: register the service worker so the site can be added to a home
   screen and still open (with the last calendar it saw) without a signal.
   On the home page, the "Use it like an app" note hides once the site is
   running as an installed app, and gets a one-tap Install button where the
   browser offers one (Chrome and Edge on Android and computers). */
if ('serviceWorker' in navigator && location.protocol === 'https:') {
  window.addEventListener('load', function () {
    navigator.serviceWorker.register('/sw.js').catch(function () { /* the site works without it */ });
  });
}
// Offline, the app shows the meetings it last saved; say so up top.
(function () {
  function offlineNote() {
    var bar = document.querySelector('.notice');
    if (!bar) return;
    var note = document.getElementById('offline-note');
    if (navigator.onLine) { if (note) note.remove(); return; }
    if (note) return;
    note = document.createElement('strong');
    note.id = 'offline-note';
    note.style.display = 'block';
    note.textContent = document.documentElement.lang === 'es'
      ? 'Sin conexión: mostrando las reuniones guardadas en este dispositivo. Pueden estar desactualizadas.'
      : 'You’re offline. Showing the meetings saved on this device, which may be out of date.';
    bar.appendChild(note);
  }
  window.addEventListener('online', offlineNote);
  window.addEventListener('offline', offlineNote);
  document.addEventListener('DOMContentLoaded', offlineNote);
})();
(function () {
  var installed = function () { return window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true; };
  var tip = function () { return document.getElementById('app-tip'); };
  var prompt = null;
  function hideIfInstalled() { var t = tip(); if (t && installed()) t.hidden = true; }
  function offerButton() {
    var t = tip();
    if (!t || !prompt || installed() || t.querySelector('.btn')) return;
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'btn';
    b.style.marginTop = '12px';
    b.textContent = document.documentElement.lang === 'es' ? 'Instalar la aplicación' : 'Install the app';
    b.addEventListener('click', function () {
      if (!prompt) return;
      prompt.prompt();
      prompt.userChoice.then(function () { prompt = null; b.remove(); });
    });
    t.appendChild(b);
  }
  window.addEventListener('beforeinstallprompt', function (e) { e.preventDefault(); prompt = e; offerButton(); });
  window.addEventListener('appinstalled', function () { var t = tip(); if (t) t.hidden = true; });
  document.addEventListener('DOMContentLoaded', function () { hideIfInstalled(); offerButton(); });
})();
