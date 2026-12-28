// The Legislature, day by day (shared by the Civics sites): committee meetings by day, with the bills
// on each agenda, topic filters and the links people need to weigh in.
(function () {
  'use strict';

  var CIVICS = window.CIVICS || {};  // state.js, written by the page builder from state.yml
  var LEG = CIVICS.legislature || {};
  var SESSION_START = LEG.session_start || '';  // the next session's first day
  // Pages under es/ set <html lang="es" data-base="../">: Spanish wording,
  // dates in es-US, and data one folder up. Committee names, bill titles and
  // agenda text come from the Legislature and stay in English.
  var ES = (document.documentElement.lang || '').slice(0, 2) === 'es';
  var BASE = document.documentElement.getAttribute('data-base') || '';
  var LOCALE = ES ? 'es-US' : 'en-US';
  var TOPICS = ES ? {
    justice: 'Sistema penal y seguridad pública',
    housing: 'Vivienda y personas sin hogar',
    education: 'Escuelas y universidades',
    health: 'Salud y salud mental',
    elections: 'Elecciones y gobierno estatal',
    environment: 'Medio ambiente, energía y tierras',
    transportation: 'Transporte',
    budget: 'Presupuesto e impuestos',
    labor: 'Trabajadores y empleos',
    families: 'Familias y servicios humanos',
    tribes: 'Relaciones con las tribus',
    business: 'Negocios, consumidores y tecnología',
    local: 'Ciudades y condados'
  } : {
    justice: 'Criminal legal & public safety',
    housing: 'Housing & homelessness',
    education: 'Schools & colleges',
    health: 'Health & behavioral health',
    elections: 'Elections & state government',
    environment: 'Environment, energy & land',
    transportation: 'Transportation',
    budget: 'Budget & taxes',
    labor: 'Workers & jobs',
    families: 'Families & human services',
    tribes: 'Tribal relations',
    business: 'Business, consumers & tech',
    local: 'Cities & counties'
  };
  // Our own wording in Spanish. Plural forms are picked by count where used.
  var S = ES ? {
    today: 'Hoy', tomorrow: 'Mañana', hearingOpen: 'Audiencia pública: se aceptan testimonios',
    possibleVote: 'Posible votación del comité', vote: 'Votación del comité', briefing: 'Sesión informativa',
    oneBill: '1 proyecto de ley en la agenda', bills: function (n) { return n + ' proyectos de ley en la agenda'; },
    otherBills: function (n) { return 'y ' + n + (n === 1 ? ' proyecto de ley más' : ' proyectos de ley más') + ' en esta agenda'; },
    tba: 'Hora por confirmar', cancelled: 'Cancelada', publicHearing: 'Audiencia pública', committee: 'Reunión de comité', workSession: 'Sesión de trabajo',
    onAgenda: 'En la agenda', more: function (n) { return 'y ' + n + ' más'; },
    agenda: 'Agenda completa (en inglés)', testify: 'Testificar o registrarse (en inglés)', tvw: (LEG.watch_es || 'Ver en vivo') + ' (en inglés)', addCal: 'Agregar a mi calendario', contact: 'Contacte a sus legisladores',
    allUpcoming: 'Todas las próximas', meetings: function (n) { return n + (n === 1 ? ' reunión' : ' reuniones'); },
    hearings: function (n) { return n + (n === 1 ? ' audiencia pública' : ' audiencias públicas'); },
    noBills: 'Ninguna agenda de comité incluye proyectos de ley en este momento. Las audiencias de proyectos de ley aparecerán aquí cuando la Legislatura las programe, sobre todo durante la sesión que empieza cada enero.',
    noMatch: 'Ninguna reunión de comité próxima coincide. Pruebe otra palabra u otro tema, o vuelva a revisar cuando los comités publiquen sus agendas.',
    noneDay: function (today) { return 'No hay reuniones de comités programadas ' + (today ? 'hoy' : 'en este día') + '.'; },
    noneAll: 'Todavía no hay reuniones de comités programadas.',
    between: ' ' + (LEG.between_es || 'Entre sesiones, los comités se reúnen solo unos pocos días al mes.'),
    topicAll: function (t) { return t + ': todas las próximas'; }, allMeetings: 'Todas las próximas reuniones de comités',
    refreshed: 'Actualizado el ', failed: 'La lista de reuniones no se cargó. Actualice la página o consulte el calendario de comités de la Legislatura en ' + (LEG.schedule_label || 'su sitio') + ' (en inglés).'
  } : {
    today: 'Today', tomorrow: 'Tomorrow', hearingOpen: 'Public hearing: testimony welcome',
    possibleVote: 'Possible committee vote', vote: 'Committee vote', briefing: 'Briefing',
    oneBill: '1 bill on the agenda', bills: function (n) { return n + ' bills on the agenda'; },
    otherBills: function (n) { return 'and ' + n + ' other ' + (n === 1 ? 'bill' : 'bills') + ' on this agenda'; },
    tba: 'Time TBA', cancelled: 'Cancelled', publicHearing: 'Public hearing', committee: 'Committee meeting', workSession: 'Work session',
    onAgenda: 'On the agenda', more: function (n) { return 'and ' + n + ' more'; },
    agenda: 'Full agenda', testify: LEG.testify_label || 'Testify or sign in', tvw: LEG.watch || 'Watch live', addCal: 'Add to my calendar', contact: 'Contact your legislators',
    allUpcoming: 'All upcoming', meetings: function (n) { return n + (n === 1 ? ' meeting' : ' meetings'); },
    hearings: function (n) { return n + (n === 1 ? ' public hearing' : ' public hearings'); },
    noBills: 'No committee agenda lists bills right now. Bill hearings show up here once the Legislature schedules them, mostly during the session that starts each January.',
    noMatch: 'No upcoming committee meetings match. Try another word or topic, or check back as committees post their agendas.',
    noneDay: function (today) { return 'No committee meetings are scheduled ' + (today ? 'today' : 'on this day') + '.'; },
    noneAll: 'No committee meetings are scheduled yet.',
    between: ' ' + (LEG.between || 'Between sessions, committees meet only a few days a month.'),
    topicAll: function (t) { return t + ': all upcoming'; }, allMeetings: 'All upcoming committee meetings',
    refreshed: 'Last refreshed ', failed: 'The meeting list didn’t load. Refresh the page, or see the Legislature’s committee schedule at ' + (LEG.schedule_label || 'its website') + '.'
  };

  var state = { events: [], day: '', topic: '', q: '' };
  var $ = function (id) { return document.getElementById(id); };
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }
  function safeUrl(url) { return /^https?:\/\//i.test(url || '') ? url : ''; }
  function parts(iso) {
    var m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso);
    return { y: +m[1], mo: +m[2], d: +m[3], h: +m[4], mi: +m[5], key: m[1] + '-' + m[2] + '-' + m[3] };
  }
  function clock(p) {
    var h = p.h % 12 || 12;
    return h + (p.mi ? ':' + String(p.mi).padStart(2, '0') : '') + (p.h < 12 ? (ES ? ' a. m.' : ' AM') : (ES ? ' p. m.' : ' PM'));
  }
  function todayKey() { return new Date().toLocaleDateString('en-CA', { timeZone: CIVICS.timezone || 'America/Los_Angeles' }).slice(0, 10); }
  function addDays(key, n) {
    var d = new Date(key + 'T12:00:00Z');
    d.setUTCDate(d.getUTCDate() + n);
    return d.toISOString().slice(0, 10);
  }
  function cap(s) { return s.charAt(0).toUpperCase() + s.slice(1); }
  function longDay(key) {
    return cap(new Date(key + 'T12:00:00').toLocaleDateString(LOCALE, { weekday: 'long', month: 'long', day: 'numeric' }));
  }
  function shortDay(key) {
    var t = todayKey();
    if (key === t) return S.today;
    if (key === addDays(t, 1)) return S.tomorrow;
    return cap(new Date(key + 'T12:00:00').toLocaleDateString(LOCALE, { weekday: 'short', month: 'short', day: 'numeric' }));
  }

  function isHearing(e) {
    return /public hearing/i.test(e.note || '') || (e.bills || []).some(function (b) { return /public hearing/i.test(b.kind || ''); });
  }
  // What a bill's agenda line means for someone who wants to take part.
  function kindLabel(kind) {
    if (/public hearing/i.test(kind)) return S.hearingOpen;
    // The word for the meeting where a committee votes: "executive session"
    // in Washington, "work session" in Oregon (pages.legislature.vote_word).
    var vote = new RegExp(LEG.vote_word || 'executive', 'i');
    if (vote.test(kind)) return /possible/i.test(kind) ? S.possibleVote : S.vote;
    if (/work session|informational/i.test(kind)) return S.briefing;
    return kind || '';
  }
  // A bill's page: its own link, or the state's address pattern (state.yml
  // pages.legislature.bill_url: {num} 1001, {pad} the number padded
  // as Idaho writes it (H0101, SCR015), {prefix} H, {id} HB 1001,
  // {idns} HB1001, {year}, {session}).
  function billUrl(b, e) {
    if (b.url) return b.url;
    var m = /^(\D+?)\s*(\d+)$/.exec(b.id || '');
    if (!LEG.bill_url || !m) return '';
    if (/\{session\}/.test(LEG.bill_url) && !b.session) return '';
    return LEG.bill_url.replace('{pad}', ('000' + m[2]).slice(m[1].length > 1 ? -3 : -4)).replace('{num}', m[2])
      .replace('{prefix}', encodeURIComponent(m[1])).replace('{idns}', encodeURIComponent(m[1] + m[2]))
      .replace('{id}', encodeURIComponent(b.id)).replace('{year}', e.start.slice(0, 4))
      .replace('{session}', encodeURIComponent(b.session || ''));
  }
  function billMatches(b) {
    if (state.topic && (b.topics || []).indexOf(state.topic) === -1) return false;
    if (state.q) {
      var hay = (b.id + ' ' + b.id.replace(/\s+/g, '') + ' ' + (b.about || '')).toLowerCase();
      if (!state.q.toLowerCase().split(/\s+/).filter(Boolean).every(function (w) { return hay.indexOf(w) !== -1; })) return false;
    }
    return true;
  }
  function eventMatches(e) {
    if (state.topic && (e.topics || []).indexOf(state.topic) === -1) return false;
    if (state.q) {
      var hay = [e.title, e.location, (e.highlights || []).join(' ')].concat((e.bills || []).map(function (b) {
        return b.id + ' ' + b.id.replace(/\s+/g, '') + ' ' + (b.about || '');
      })).join(' ').toLowerCase();
      if (!state.q.toLowerCase().split(/\s+/).filter(Boolean).every(function (w) { return hay.indexOf(w) !== -1; })) return false;
    }
    return true;
  }
  function filtering() { return !!(state.topic || state.q); }

  function icsLink(e) {
    var p = parts(e.start);
    var stamp = '' + p.y + String(p.mo).padStart(2, '0') + String(p.d).padStart(2, '0') + 'T' + String(p.h).padStart(2, '0') + String(p.mi).padStart(2, '0') + '00';
    var esc = function (s) { return String(s || '').replace(/([\\;,])/g, '\\$1').replace(/\n/g, '\\n'); };
    var lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//' + CIVICS.site + '//EN', 'BEGIN:VEVENT', 'UID:' + e.id + '@' + String(CIVICS.site).toLowerCase(),
      'DTSTART;TZID=' + (CIVICS.timezone || 'America/Los_Angeles') + ':' + stamp, 'SUMMARY:' + esc(e.title + ' (Legislature)'),
      'LOCATION:' + esc(e.location), 'URL:' + (safeUrl(e.url) || ''), 'END:VEVENT', 'END:VCALENDAR'];
    return 'data:text/calendar;charset=utf-8,' + encodeURIComponent(lines.join('\r\n'));
  }

  function billBlock(e) {
    var bills = e.bills || [];
    var shown = filtering() ? bills.filter(billMatches) : bills;
    // A meeting can match by its committee or work-session topics with no
    // single bill matching; show the whole agenda then.
    if (filtering() && !shown.length) shown = bills;
    var box = el('div', 'agenda');
    box.appendChild(el('p', 'agenda-label', bills.length === 1 ? S.oneBill : S.bills(bills.length)));
    var ul = el('ul', 'bill-list');
    shown.forEach(function (b) {
      var li = el('li');
      var href = billUrl(b, e);
      var a = el(href ? 'a' : 'strong', null, b.id);
      if (href) { a.href = href; a.rel = 'noopener'; if (ES) a.hreflang = 'en'; }
      li.appendChild(a);
      if (b.about) li.appendChild(document.createTextNode(' ' + b.about));
      var k = kindLabel(b.kind || '');
      if (k) li.appendChild(el('span', 'bill-kind' + (k === S.hearingOpen ? ' open' : ''), k));
      ul.appendChild(li);
    });
    box.appendChild(ul);
    var rest = bills.length - shown.length;
    if (rest > 0) box.appendChild(el('p', 'more-items', S.otherBills(rest)));
    return box;
  }

  function card(e) {
    var p = parts(e.start);
    var art = el('article', 'event' + (e.cancelled ? ' is-cancelled' : ''));
    art.appendChild(el('div', 'when', e.all_day ? S.tba : clock(p)));
    var what = el('div', 'what');
    var tags = el('div', 'tag-row');
    if (e.cancelled) tags.appendChild(el('span', 'tag cancelled', S.cancelled));
    else if (isHearing(e)) tags.appendChild(el('span', 'tag open', S.publicHearing));
    else tags.appendChild(el('span', 'tag', (e.bills || []).length ? S.committee : S.workSession));
    // A busy committee can touch many topics; two tags are enough to scan by,
    // with the topic being followed always shown first.
    var tops = (e.topics || []).filter(function (t) { return TOPICS[t]; });
    if (state.topic && tops.indexOf(state.topic) > 0) tops = [state.topic].concat(tops.filter(function (t) { return t !== state.topic; }));
    tops.slice(0, 2).forEach(function (t) { tags.appendChild(el('span', 'tag topic', TOPICS[t])); });
    what.appendChild(tags);
    what.appendChild(el('h3', null, e.title));
    what.appendChild(el('p', 'meta', e.location || LEG.capitol || ''));
    if ((e.bills || []).length) what.appendChild(billBlock(e));
    else if ((e.highlights || []).length) {
      var box = el('div', 'agenda');
      box.appendChild(el('p', 'agenda-label', S.onAgenda));
      var ul = el('ul');
      e.highlights.forEach(function (h) { ul.appendChild(el('li', null, h)); });
      if (e.highlights_more) ul.appendChild(el('li', 'more-items', S.more(e.highlights_more)));
      box.appendChild(ul);
      what.appendChild(box);
    }
    art.appendChild(what);

    var actions = el('div', 'actions');
    var link = function (href, text, download, english) {
      var a = el('a', null, text);
      if (english && ES) a.hreflang = 'en';
      a.href = href;
      a.setAttribute('aria-label', text + ': ' + e.title + ', ' + longDay(p.key));
      if (download) a.download = download; else a.rel = 'noopener';
      actions.appendChild(a);
    };
    if (safeUrl(e.url)) link(e.url, S.agenda, null, true);
    if (!e.cancelled && isHearing(e) && LEG.testify_url) link(LEG.testify_url, S.testify, null, true);
    // Oregon streams each meeting on its own OLIS page (watch_url: agenda).
    var watch = LEG.watch_url === 'agenda' ? safeUrl(e.url) : LEG.watch_url;
    if (!e.cancelled && watch) link(watch, S.tvw, null, true);
    // Every bill and hearing leads to the people who vote on it (My Reps).
    if (!e.cancelled && (e.bills || []).length) link('reps.html', S.contact);
    if (!e.cancelled) link(icsLink(e), S.addCal, String(CIVICS.site).toLowerCase() + '-hearing.ics');
    art.appendChild(actions);
    return art;
  }

  function upcoming() {
    var from = todayKey();
    return state.events.filter(function (e) { return e.category === 'legislature' && e.start.slice(0, 10) >= from; });
  }

  function renderDays() {
    var box = $('days');
    box.textContent = '';
    var t = todayKey(), counts = {};
    upcoming().forEach(function (e) { var k = e.start.slice(0, 10); counts[k] = (counts[k] || 0) + 1; });
    var keys = Object.keys(counts).sort().slice(0, 8);
    if (keys.indexOf(t) === -1) keys.unshift(t);
    var all = el('button', 'chip', S.allUpcoming);
    all.type = 'button';
    all.setAttribute('aria-pressed', String(state.day === 'all'));
    all.addEventListener('click', function () { state.day = 'all'; update(); });
    keys.forEach(function (k) {
      var b = el('button', 'chip', shortDay(k) + (counts[k] ? ' (' + counts[k] + ')' : ''));
      b.type = 'button';
      b.setAttribute('aria-pressed', String(state.day === k));
      b.setAttribute('aria-label', longDay(k) + ': ' + S.meetings(counts[k] || 0));
      b.addEventListener('click', function () { state.day = k; update(); });
      box.appendChild(b);
    });
    box.appendChild(all);
  }

  function renderTopics() {
    var present = {};
    upcoming().forEach(function (e) { (e.topics || []).forEach(function (t) { present[t] = true; }); });
    var keys = Object.keys(TOPICS).filter(function (k) { return present[k] || k === state.topic; });
    $('topics-wrap').hidden = !keys.length;
    var box = $('topics');
    box.textContent = '';
    keys.forEach(function (k) {
      var b = el('button', 'chip', TOPICS[k]);
      b.type = 'button';
      b.setAttribute('aria-pressed', String(state.topic === k));
      b.addEventListener('click', function () {
        state.topic = state.topic === k ? '' : k;
        if (state.topic) state.day = 'all';
        update();
      });
      box.appendChild(b);
    });
  }

  function emptyMessage() {
    var t = todayKey();
    // Between sessions no agenda carries bills, so a bill number can't match.
    if (state.q && /^(?:[a-z]{0,3}[hs]b|[hs]j[rm]|[hs]cr)\s*\d{3,4}$/i.test(state.q) &&
        !state.events.some(function (e) { return e.bills && e.bills.length; })) {
      return S.noBills;
    }
    if (filtering()) return S.noMatch;
    var msg = state.day === 'all' ? S.noneAll : S.noneDay(state.day === t);
    if (t < SESSION_START) msg += S.between;
    return msg;
  }

  function renderList() {
    var list = $('list');
    list.textContent = '';
    var rows = upcoming().filter(eventMatches);
    if (state.day !== 'all') rows = rows.filter(function (e) { return e.start.slice(0, 10) === state.day; });
    rows.sort(function (a, b) { return a.start < b.start ? -1 : a.start > b.start ? 1 : a.title.localeCompare(b.title); });

    var hearings = rows.filter(function (e) { return !e.cancelled && isHearing(e); }).length;
    $('day-heading').textContent = state.day === 'all'
      ? (state.topic ? S.topicAll(TOPICS[state.topic]) : S.allMeetings)
      : longDay(state.day);
    $('day-count').textContent = S.meetings(rows.length) + (hearings ? ' · ' + S.hearings(hearings) : '');

    if (!rows.length) { list.appendChild(el('p', 'empty', emptyMessage())); return; }
    var last = '';
    rows.forEach(function (e) {
      var k = e.start.slice(0, 10);
      if (state.day === 'all' && k !== last) { list.appendChild(el('h3', 'day-head', longDay(k))); last = k; }
      list.appendChild(card(e));
    });
  }

  function saveUrl() {
    var q = new URLSearchParams();
    if (state.day && state.day !== todayKey()) q.set('day', state.day);
    if (state.topic) q.set('topic', state.topic);
    if (state.q) q.set('q', state.q);
    var s = q.toString();
    try { history.replaceState(null, '', location.pathname + (s ? '?' + s : '')); } catch (err) { /* file:// */ }
  }

  function update() { renderDays(); renderTopics(); renderList(); saveUrl(); }

  function start() {
    var params = new URLSearchParams(location.search);
    state.topic = TOPICS[params.get('topic')] ? params.get('topic') : '';
    state.q = (params.get('q') || '').slice(0, 80);
    var d = params.get('day') || '';
    state.day = /^\d{4}-\d{2}-\d{2}$/.test(d) || d === 'all' ? d : '';
    $('bill').value = state.q;
    var timer;
    $('bill').addEventListener('input', function () {
      clearTimeout(timer);
      timer = setTimeout(function () {
        state.q = $('bill').value.trim().slice(0, 80);
        if (state.q) state.day = 'all';
        update();
      }, 200);
    });

    loadEvents(BASE).then(function (data) {
      state.events = data.events || [];
      if (data.generated) {
        $('updated').textContent = S.refreshed + new Date(data.generated).toLocaleDateString(LOCALE, { month: 'long', day: 'numeric', year: 'numeric' }) + '.';
      }
      if (!state.day) {
        // Open on today, or on the next day that has meetings.
        var t = todayKey();
        var next = upcoming().map(function (e) { return e.start.slice(0, 10); }).sort()[0];
        state.day = filtering() ? 'all' : (upcoming().some(function (e) { return e.start.slice(0, 10) === t; }) || !next ? t : next);
      }
      update();
    }).catch(function () {
      $('list').textContent = '';
      $('list').appendChild(el('p', 'empty', S.failed));
    });
  }
  // data/calendar.json leaves out fields at their default value, and an end
  // time equal to the start (pipeline/build.py, slim_events). Fill them back in.
  function unpack(e) {
    var defaults = { agenda_url: '', note: '', location: '', url: '', cancelled: false, all_day: false };
    Object.keys(defaults).forEach(function (k) { if (!(k in e)) e[k] = defaults[k]; });
    if (!('end' in e)) e.end = e.start;
    return e;
  }
  // The trimmed calendar file, or the full events.json until the nightly build has written it.
  function loadEvents(base) {
    return fetch(base + 'data/calendar.json').then(function (r) {
      if (!r.ok) throw new Error('no calendar.json');
      return r.json();
    }).catch(function () {
      return fetch(base + 'data/events.json').then(function (r) { return r.json(); });
    }).then(function (data) {
      data.events = (data.events || []).map(unpack);
      return data;
    });
  }

  // Bills we're following: data/bills.json, written each night by the
  // engine's civics/bills.py from the site's pipeline/bills.yml. Hidden when
  // the site follows no bills.
  var F = ES ? {
    count: function (n) { return n + (n === 1 ? ' proyecto de ley' : ' proyectos de ley'); },
    latest: 'Lo último: ', by: 'Patrocinador principal: ', notYet: 'Los detalles aparecerán cuando la Legislatura lo publique.',
    hearing: 'Audiencia pública programada', updated: function (d) { return 'Actualizado ' + d; },
    page: 'Página del proyecto (en inglés)', meetings: 'Ver sus reuniones', contact: 'Contacte a sus legisladores',
    now: function (v) { return 'Versión actual: ' + v; }
  } : {
    count: function (n) { return n + (n === 1 ? ' bill' : ' bills'); },
    latest: 'Latest: ', by: 'Prime sponsor: ', notYet: 'Details show here once the Legislature posts it.',
    hearing: 'Public hearing scheduled', updated: function (d) { return 'Updated ' + d; },
    page: 'Bill page', meetings: 'See its meetings', contact: 'Contact your legislators',
    now: function (v) { return 'Now ' + v; }
  };
  function shortDate(key) {
    return key ? new Date(key + 'T12:00:00').toLocaleDateString(LOCALE, { month: 'short', day: 'numeric' }) : '';
  }
  function followCard(b) {
    var art = el('article', 'event follow');
    var what = el('div', 'what');
    var tags = el('div', 'tag-row');
    var next = (b.next || []).filter(function (m) { return m.start.slice(0, 10) >= todayKey(); });
    if (next.some(function (m) { return /public hearing/i.test(m.kind || ''); })) tags.appendChild(el('span', 'tag open', F.hearing));
    if (b.changed && b.changed >= addDays(todayKey(), -6)) tags.appendChild(el('span', 'tag fresh', F.updated(shortDate(b.changed))));
    if (tags.childNodes.length) what.appendChild(tags);
    var h = el('h3');
    var href = safeUrl(b.url);
    var id = el(href ? 'a' : 'span', 'follow-id', b.id);
    if (href) { id.href = href; id.rel = 'noopener'; if (ES) id.hreflang = 'en'; }
    h.appendChild(id);
    if (b.title) h.appendChild(document.createTextNode(b.title));
    what.appendChild(h);
    if (b.long && b.long !== b.title) what.appendChild(el('p', 'meta', b.long));
    if (!b.title) what.appendChild(el('p', 'meta', F.notYet));
    if (b.sponsor) what.appendChild(el('p', 'meta', F.by + b.sponsor));
    if (b.action) {
      var latest = el('p', 'latest');
      latest.appendChild(el('strong', null, F.latest));
      latest.appendChild(document.createTextNode(b.action + (b.action_date ? ' (' + shortDate(b.action_date) + ')' : '')));
      what.appendChild(latest);
    }
    if (b.version && b.id && b.version.replace(/\s+/g, '') !== b.id.replace(/\s+/g, '')) what.appendChild(el('p', 'meta', F.now(b.version)));
    next.slice(0, 2).forEach(function (m) {
      var p = parts(m.start);
      what.appendChild(el('p', 'next', (kindLabel(m.kind) || S.committee) + ' · ' + shortDay(p.key) + ', ' + clock(p) + ' · ' + m.committee));
    });
    var actions = el('div', 'actions');
    if (href) { var a = el('a', null, F.page); a.href = href; a.rel = 'noopener'; if (ES) a.hreflang = 'en'; actions.appendChild(a); }
    var see = el('a', null, F.meetings);
    see.href = '?q=' + encodeURIComponent(b.id);
    see.addEventListener('click', function (ev) {
      ev.preventDefault();
      state.q = b.id; state.day = 'all'; $('bill').value = b.id;
      update();
      $('day-heading').scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
    actions.appendChild(see);
    var reps = el('a', null, F.contact); reps.href = 'reps.html'; actions.appendChild(reps);
    what.appendChild(actions);
    art.appendChild(what);
    return art;
  }
  function loadFollowing() {
    var box = $('following');
    if (!box) return;
    fetch(BASE + 'data/bills.json').then(function (r) {
      if (!r.ok) throw new Error('no bills.json');
      return r.json();
    }).then(function (data) {
      var bills = data.bills || [];
      if (!bills.length) return;
      var list = $('following-list');
      list.textContent = '';
      bills.forEach(function (b) { list.appendChild(followCard(b)); });
      $('following-count').textContent = F.count(bills.length);
      box.hidden = false;
    }).catch(function () { /* no bills followed: the section stays hidden */ });
  }

  var note = $('session-note');
  if (note && SESSION_START && todayKey() >= SESSION_START) note.hidden = true;
  start();
  loadFollowing();
})();
