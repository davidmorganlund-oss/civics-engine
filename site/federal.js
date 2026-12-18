// Have your say in D.C.: what the U.S. House has scheduled for a floor vote,
// and federal rules open for public comment, from data/federal.json
// (pipeline/federal.py, rebuilt nightly). Lists and links only; no positions.
(function () {
  var STATE = window.CIVICS || { site: 'Civics', timezone: 'America/Los_Angeles' };  // state.js
  'use strict';

  // Pages under es/ set <html lang="es" data-base="../">. Bill titles, rule
  // titles and agency names come from the government and stay in English.
  var ES = (document.documentElement.lang || '').slice(0, 2) === 'es';
  var BASE = document.documentElement.getAttribute('data-base') || '';
  var LOCALE = ES ? 'es-US' : 'en-US';
  var TOPICS = ES ? {
    food: 'Alimentos y nutrición (SNAP, WIC, comidas escolares)',
    health: 'Salud, Medicare y Medicaid',
    education: 'Escuelas y ayuda estudiantil',
    housing: 'Vivienda',
    work: 'Trabajadores y empleos',
    retirement: 'Seguro Social y discapacidad',
    veterans: 'Veteranos',
    environment: 'Medio ambiente y vida silvestre',
    lands: 'Tierras públicas y asuntos tribales',
    farms: 'Agricultura y zonas rurales',
    energy: 'Energía',
    immigration: 'Inmigración',
    consumers: 'Consumidores y finanzas'
  } : {
    food: 'Food & nutrition (SNAP, WIC, school meals)',
    health: 'Health, Medicare & Medicaid',
    education: 'Schools & student aid',
    housing: 'Housing',
    work: 'Workers & jobs',
    retirement: 'Social Security & disability',
    veterans: 'Veterans',
    environment: 'Environment & wildlife',
    lands: 'Public lands & tribal affairs',
    farms: 'Farms & rural',
    energy: 'Energy',
    immigration: 'Immigration',
    consumers: 'Consumers & money'
  };
  var S = ES ? {
    thisWeek: 'Esta semana', nextWeek: 'La próxima semana', weekOf: 'Semana del ',
    suspension: 'Votación rápida (necesita dos tercios para aprobarse)',
    suspensionNote: 'Debate breve, sin enmiendas. Suele usarse para proyectos con amplio apoyo.',
    rule: 'Debate bajo una regla',
    ruleNote: 'La Cámara primero vota una “regla” que fija cuánto tiempo se debate y qué enmiendas se permiten.',
    details: 'Detalles en Congress.gov (en inglés)', text: 'Texto (en inglés)',
    houseSchedule: 'Calendario oficial de la Cámara (en inglés)',
    contact: '¿Tiene una opinión sobre alguno de estos? Contacte a sus miembros del Congreso',
    noHouse: 'La Cámara no ha publicado votaciones para esta semana ni para la próxima. Suele publicar el calendario el viernes anterior. Cuando la Cámara no está en sesión, no hay votaciones.',
    items: function (n) { return n + (n === 1 ? ' asunto' : ' asuntos'); },
    rules: function (n) { return n + (n === 1 ? ' propuesta abierta' : ' propuestas abiertas'); },
    allTopics: 'Todos los temas',
    closesToday: 'Cierra hoy', closesTomorrow: 'Cierra mañana',
    closesIn: function (n) { return 'Cierra en ' + n + ' días'; },
    closesOn: 'Comentarios hasta el ',
    significant: 'Regla significativa',
    what: 'Qué propone (resumen de la agencia, en inglés)',
    comment: 'Enviar un comentario (en inglés)', read: 'Leer la propuesta (en inglés)', addCal: 'Agregar la fecha límite a mi calendario',
    noComments: 'Ninguna propuesta abierta coincide. Pruebe otro tema u otra palabra.',
    noMatchHouse: 'Ningún asunto de la Cámara coincide con su búsqueda.',
    refreshed: 'Actualizado el ', failed: 'La lista no se cargó. Actualice la página o visite congress.gov y regulations.gov (en inglés).',
    showAll: function (n) { return 'Mostrar los ' + n; },
    docket: 'Expediente ', write: 'Escribirle', site: 'Sitio web'
  } : {
    thisWeek: 'This week', nextWeek: 'Next week', weekOf: 'Week of ',
    suspension: 'Fast-track vote (needs two-thirds to pass)',
    suspensionNote: 'Short debate and no amendments. Usually used for bills with broad support.',
    rule: 'Debate under a rule',
    ruleNote: 'The House first votes on a “rule” that sets how long the bill is debated and which amendments are allowed.',
    details: 'Details on Congress.gov', text: 'Text',
    houseSchedule: 'The House’s official schedule',
    contact: 'Have a view on one of these? Contact your members of Congress',
    noHouse: 'The House hasn’t posted floor votes for this week or next. It usually posts the schedule the Friday before. When the House is out of session there are no votes.',
    items: function (n) { return n + (n === 1 ? ' item' : ' items'); },
    rules: function (n) { return n + (n === 1 ? ' open proposal' : ' open proposals'); },
    allTopics: 'All topics',
    closesToday: 'Closes today', closesTomorrow: 'Closes tomorrow',
    closesIn: function (n) { return 'Closes in ' + n + ' days'; },
    closesOn: 'Comments due ',
    significant: 'Significant rule',
    what: 'What it proposes (the agency’s summary)',
    comment: 'Comment now', read: 'Read the proposal', addCal: 'Add the deadline to my calendar',
    noComments: 'No open proposals match. Try another topic or word.',
    noMatchHouse: 'No House floor items match your search.',
    refreshed: 'Last refreshed ', failed: 'The list didn’t load. Refresh the page, or visit congress.gov and regulations.gov.',
    showAll: function (n) { return 'Show all ' + n; },
    docket: 'Docket ', write: 'Write to them', site: 'Website'
  };

  var SHOW = 10;
  var state = { data: null, week: 0, topic: '', q: '' };
  var $ = function (id) { return document.getElementById(id); };
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }
  function safeUrl(url) { return /^https?:\/\//i.test(url || '') ? url.replace(/^http:\/\//i, 'https://') : ''; }
  function outLink(href, text, label) {
    var a = el('a', null, text);
    a.href = href;
    a.rel = 'noopener';
    if (ES) a.hreflang = 'en';
    if (label) a.setAttribute('aria-label', label);
    return a;
  }
  function cap(s) { return s.charAt(0).toUpperCase() + s.slice(1); }
  function todayKey() { return new Date().toLocaleDateString('en-CA', { timeZone: STATE.timezone }).slice(0, 10); }
  function daysUntil(key) {
    return Math.round((Date.parse(key + 'T12:00:00Z') - Date.parse(todayKey() + 'T12:00:00Z')) / 864e5);
  }
  function longDate(key, weekday) {
    var opts = { month: 'long', day: 'numeric' };
    if (weekday) opts.weekday = 'long';
    return cap(new Date(key + 'T12:00:00').toLocaleDateString(LOCALE, opts));
  }
  function words(q) { return q.toLowerCase().split(/\s+/).filter(Boolean); }
  function matches(hay, q) {
    hay = hay.toLowerCase();
    return words(q).every(function (w) { return hay.indexOf(w) !== -1; });
  }

  // ---------- House floor ----------

  function weeks() {
    var monday = new Date(todayKey() + 'T12:00:00Z');
    monday.setUTCDate(monday.getUTCDate() - ((monday.getUTCDay() + 6) % 7));
    var thisWeek = monday.toISOString().slice(0, 10);
    return ((state.data && state.data.house) || []).filter(function (w) { return w.week >= thisWeek; })
      .map(function (w) { w.label = w.week === thisWeek ? S.thisWeek : S.nextWeek; return w; });
  }

  function itemMatches(i) {
    if (!state.q) return true;
    return matches(i.bill + ' ' + i.bill.replace(/[\s.]/g, '') + ' ' + i.title, state.q);
  }

  function renderWeekChips(list) {
    var box = $('weeks');
    box.textContent = '';
    box.hidden = list.length < 2;
    list.forEach(function (w, n) {
      var b = el('button', 'chip', w.label + ' (' + w.items.length + ')');
      b.type = 'button';
      b.setAttribute('aria-pressed', String(state.week === n));
      b.setAttribute('aria-label', S.weekOf + longDate(w.week) + ': ' + S.items(w.items.length));
      b.addEventListener('click', function () { state.week = n; renderHouse(); });
      box.appendChild(b);
    });
  }

  function houseGroup(title, note, items) {
    var art = el('article', 'event');
    var what = el('div', 'what');
    what.appendChild(el('h3', null, title));
    if (note) what.appendChild(el('p', 'meta', note));
    var ul = el('ul', 'bill-list');
    // A week can hold 60 fast-track bills; show the first few unless searching.
    var cut = state.q || items.length <= SHOW ? items.length : SHOW - 2;
    items.forEach(function (i, n) {
      var li = el('li');
      if (n >= cut) li.hidden = true;
      var url = safeUrl(i.url);
      if (url) li.appendChild(outLink(url, i.bill || S.details, (i.bill || '') + ': ' + S.details));
      else if (i.bill) li.appendChild(el('strong', null, i.bill));
      li.appendChild(document.createTextNode(' ' + i.title));
      var t = safeUrl(i.text_url);
      if (t) {
        li.appendChild(document.createTextNode(' '));
        var a = outLink(t, S.text, S.text + ': ' + (i.bill || i.title));
        a.className = 'bill-kind';
        li.appendChild(a);
      }
      ul.appendChild(li);
    });
    what.appendChild(ul);
    if (cut < items.length) {
      var more = el('button', 'chip', S.showAll(items.length));
      more.style.alignSelf = 'flex-start';
      more.type = 'button';
      more.addEventListener('click', function () {
        Array.prototype.forEach.call(ul.children, function (li) { li.hidden = false; });
        more.remove();
        if (ul.children[cut]) { var a = ul.children[cut].querySelector('a'); if (a) a.focus(); }
      });
      what.appendChild(more);
    }
    art.appendChild(what);
    return art;
  }

  function renderHouse() {
    var list = weeks();
    if (state.week >= list.length) state.week = 0;
    renderWeekChips(list);
    var box = $('house');
    box.textContent = '';
    var w = list[state.week];
    if (!w || !w.items.length) {
      $('house-count').textContent = '';
      box.appendChild(el('p', 'empty', S.noHouse));
      return;
    }
    var items = w.items.filter(itemMatches);
    $('house-count').textContent = S.weekOf + longDate(w.week) + ' · ' + S.items(items.length);
    if (!items.length) { box.appendChild(el('p', 'empty', S.noMatchHouse)); return; }
    // Keep the House's own order of categories: suspensions, then rules, then the rest.
    var groups = [], byKey = {};
    items.forEach(function (i) {
      var key = i.kind === 'other' ? 'other:' + i.category : i.kind;
      if (!byKey[key]) {
        var title = i.kind === 'suspension' ? S.suspension : i.kind === 'rule' ? S.rule : i.category;
        var note = i.kind === 'suspension' ? S.suspensionNote : i.kind === 'rule' ? S.ruleNote : '';
        byKey[key] = { title: title, note: note, items: [] };
        groups.push(byKey[key]);
      }
      byKey[key].items.push(i);
    });
    groups.forEach(function (g) { box.appendChild(houseGroup(g.title, g.note, g.items)); });
    // From a bill to the people who vote on it (My Reps).
    var ask = el('p', 'contact-cta');
    var a = el('a', null, S.contact);
    a.href = 'reps.html';
    ask.appendChild(a);
    box.appendChild(ask);
    var page = safeUrl(w.page);
    if (page) {
      var p = el('p', 'muted');
      p.appendChild(outLink(page, S.houseSchedule));
      box.appendChild(p);
    }
  }

  // ---------- Comment periods ----------

  function open() {
    var t = todayKey();
    return ((state.data && state.data.comments) || []).filter(function (r) { return r.closes >= t; });
  }

  function ruleMatches(r) {
    if (state.topic && r.topic !== state.topic) return false;
    if (state.q && !matches([r.title, r.abstract, (r.agencies || []).join(' '), r.docket].join(' '), state.q)) return false;
    return true;
  }

  function icsLink(r) {
    var d = r.closes.replace(/-/g, '');
    var next = new Date(r.closes + 'T12:00:00Z');
    next.setUTCDate(next.getUTCDate() + 1);
    var esc = function (s) { return String(s || '').replace(/([\\;,])/g, '\\$1').replace(/\n/g, '\\n'); };
    var lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//' + STATE.site + '//EN', 'BEGIN:VEVENT', 'UID:fr-' + r.id + '@' + STATE.site.toLowerCase(),
      'DTSTART;VALUE=DATE:' + d, 'DTEND;VALUE=DATE:' + next.toISOString().slice(0, 10).replace(/-/g, ''),
      'SUMMARY:' + esc('Comments close: ' + r.title), 'URL:' + safeUrl(r.comment_url), 'END:VEVENT', 'END:VCALENDAR'];
    return 'data:text/calendar;charset=utf-8,' + encodeURIComponent(lines.join('\r\n'));
  }

  function deadlineTag(r) {
    var n = daysUntil(r.closes);
    var text = n <= 0 ? S.closesToday : n === 1 ? S.closesTomorrow : S.closesIn(n);
    return el('span', 'tag' + (n <= 7 ? ' open' : ''), text);
  }

  function ruleCard(r) {
    var art = el('article', 'event');
    var what = el('div', 'what');
    var tags = el('div', 'tag-row');
    tags.appendChild(deadlineTag(r));
    if (TOPICS[r.topic]) tags.appendChild(el('span', 'tag topic', TOPICS[r.topic]));
    if (r.significant) tags.appendChild(el('span', 'tag topic', S.significant));
    what.appendChild(tags);
    what.appendChild(el('h3', null, r.title));
    var meta = (r.agencies || []).join(' · ');
    what.appendChild(el('p', 'meta', S.closesOn + longDate(r.closes, true) + (meta ? ' · ' + meta : '')));
    if (r.abstract) {
      var det = el('details', 'bills');
      det.appendChild(el('summary', null, S.what));
      var p = el('p', null, r.abstract);
      if (ES) p.lang = 'en';
      det.appendChild(p);
      what.appendChild(det);
    }
    var actions = el('div', 'actions');
    var c = safeUrl(r.comment_url);
    if (c) actions.appendChild(outLink(c, S.comment, S.comment + ': ' + r.title));
    var u = safeUrl(r.url);
    if (u && u !== c) actions.appendChild(outLink(u, S.read, S.read + ': ' + r.title));
    var cal = el('a', null, S.addCal);
    cal.href = icsLink(r);
    cal.download = STATE.site.toLowerCase() + '-comment-deadline.ics';
    cal.setAttribute('aria-label', S.addCal + ': ' + r.title);
    actions.appendChild(cal);
    what.appendChild(actions);
    art.appendChild(what);
    return art;
  }

  function renderTopics(rows) {
    var counts = {};
    rows.forEach(function (r) { counts[r.topic] = (counts[r.topic] || 0) + 1; });
    var box = $('topics');
    box.textContent = '';
    var all = el('button', 'chip', S.allTopics + ' (' + rows.length + ')');
    all.type = 'button';
    all.setAttribute('aria-pressed', String(!state.topic));
    all.addEventListener('click', function () { state.topic = ''; renderComments(); saveUrl(); });
    box.appendChild(all);
    Object.keys(TOPICS).filter(function (k) { return counts[k] || k === state.topic; }).forEach(function (k) {
      var b = el('button', 'chip', TOPICS[k] + ' (' + (counts[k] || 0) + ')');
      b.type = 'button';
      b.setAttribute('aria-pressed', String(state.topic === k));
      b.addEventListener('click', function () { state.topic = state.topic === k ? '' : k; renderComments(); saveUrl(); });
      box.appendChild(b);
    });
  }

  function renderComments() {
    var rows = open();
    renderTopics(rows);
    var shown = rows.filter(ruleMatches);
    $('comments-count').textContent = S.rules(shown.length);
    var box = $('comments');
    box.textContent = '';
    if (!shown.length) { box.appendChild(el('p', 'empty', S.noComments)); return; }
    shown.forEach(function (r) { box.appendChild(ruleCard(r)); });
  }

  // ---------- Senators ----------

  function renderSenators(officials) {
    var box = $('senators');
    if (!box) return;
    var list = (officials && officials.congress && officials.congress.senators) || [];
    if (!list.length) return;
    box.textContent = '';
    list.forEach(function (p) {
      var li = el('li');
      li.appendChild(el('strong', null, p.name));
      var links = [];
      var form = safeUrl(p.contact_form), site = safeUrl(p.url);
      if (form) links.push(outLink(form, S.write, S.write + ': ' + p.name));
      else if (site) links.push(outLink(site, S.site, S.site + ': ' + p.name));
      if (p.phone) {
        var tel = el('a', null, p.phone);
        tel.href = 'tel:' + p.phone.replace(/[^\d+]/g, '');
        links.push(tel);
      }
      links.forEach(function (a) { li.appendChild(document.createTextNode(' · ')); li.appendChild(a); });
      box.appendChild(li);
    });
  }

  // ---------- page ----------

  function saveUrl() {
    var q = new URLSearchParams();
    if (state.topic) q.set('topic', state.topic);
    if (state.q) q.set('q', state.q);
    var s = q.toString();
    try { history.replaceState(null, '', location.pathname + (s ? '?' + s : '') + location.hash); } catch (err) { /* file:// */ }
  }

  function render() { renderHouse(); renderComments(); saveUrl(); }

  function start() {
    var params = new URLSearchParams(location.search);
    state.topic = TOPICS[params.get('topic')] ? params.get('topic') : '';
    state.q = (params.get('q') || '').slice(0, 80);
    $('find').value = state.q;
    var timer;
    $('find').addEventListener('input', function () {
      clearTimeout(timer);
      timer = setTimeout(function () { state.q = $('find').value.trim().slice(0, 80); render(); }, 200);
    });

    fetch(BASE + 'data/officials.json').then(function (r) { return r.json(); }).then(renderSenators).catch(function () {});
    fetch(BASE + 'data/federal.json').then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.json();
    }).then(function (data) {
      state.data = data;
      if (data.generated) {
        $('updated').textContent = S.refreshed + new Date(data.generated).toLocaleDateString(LOCALE, { month: 'long', day: 'numeric', year: 'numeric' }) + '.';
      }
      render();
    }).catch(function () {
      ['house', 'comments'].forEach(function (id) {
        $(id).textContent = '';
        $(id).appendChild(el('p', 'empty', S.failed));
      });
    });
  }

  start();
})();
