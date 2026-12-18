// Disaster help (shared by the Civics sites): federal disaster declarations for the state that are taking
// applications from homeowners and renters, from data/disasters.json
// (pipeline/disasters.py, rebuilt nightly from OpenFEMA, plus hand-kept
// recovery centers and local links in pipeline/disaster_help.yml).
(function () {
  var STATE = window.CIVICS || { site: 'Civics', state: '', timezone: 'America/Los_Angeles' };  // state.js
  'use strict';

  // Pages under es/ set <html lang="es" data-base="../">. FEMA's own pages and
  // most local pages are in English; DisasterAssistance.gov has Spanish.
  var ES = (document.documentElement.lang || '').slice(0, 2) === 'es';
  var BASE = document.documentElement.getAttribute('data-base') || '';
  var LOCALE = ES ? 'es-US' : 'en-US';
  var S = ES ? {
    major: 'Desastre mayor', emergency: 'Emergencia',
    applyBy: 'Solicite a más tardar el ', noDeadline: 'FEMA aún no ha publicado la fecha límite',
    daysLeft: function (n) { return n <= 0 ? 'Último día hoy' : n === 1 ? 'Queda 1 día' : 'Quedan ' + n + ' días'; },
    declared: 'Declarado el ', incident: 'Daños del ', to: ' al ',
    who: 'Pueden solicitar los residentes de: ',
    apply: 'Solicitar en DisasterAssistance.gov', fema: 'Página de FEMA sobre este desastre (en inglés)',
    addCal: 'Agregar la fecha límite a mi calendario',
    centers: 'Centros de Recuperación de Desastres', centersNote: 'Personal de FEMA y de otras agencias le ayuda a solicitar en persona. No necesita cita.',
    local: 'Ayuda local', source: 'Fuente (en inglés)',
    none: 'Ahora no hay ninguna declaración federal de desastre en ' + STATE.state + ' que acepte solicitudes de residentes. Si sufrió daños, comuníquese con la oficina de manejo de emergencias de su condado o llame al 2-1-1.',
    recentNone: 'Ninguna otra declaración en el último año.',
    pa: 'Solo para gobiernos locales y tribales (asistencia pública): ',
    closed: 'El plazo para solicitar terminó el ',
    refreshed: 'Actualizado el ', failed: 'La lista no se cargó. Actualice la página o visite DisasterAssistance.gov.'
  } : {
    major: 'Major disaster', emergency: 'Emergency',
    applyBy: 'Apply by ', noDeadline: 'FEMA hasn’t posted the deadline yet',
    daysLeft: function (n) { return n <= 0 ? 'Last day today' : n === 1 ? '1 day left' : n + ' days left'; },
    declared: 'Declared ', incident: 'Damage from ', to: ' to ',
    who: 'Residents can apply in: ',
    apply: 'Apply at DisasterAssistance.gov', fema: 'FEMA’s page for this disaster',
    addCal: 'Add the deadline to my calendar',
    centers: 'Disaster Recovery Centers', centersNote: 'FEMA and other agencies help you apply in person. No appointment needed.',
    local: 'Local help', source: 'Source',
    none: 'No federal disaster declaration in ' + STATE.state + ' is taking applications from residents right now. If you had damage, contact your county’s emergency management office or call 2-1-1.',
    recentNone: 'No other declarations in the last year.',
    pa: 'For local and tribal governments only (Public Assistance): ',
    closed: 'Applications closed ',
    refreshed: 'Last refreshed ', failed: 'The list didn’t load. Refresh the page, or visit DisasterAssistance.gov.'
  };

  var $ = function (id) { return document.getElementById(id); };
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }
  function safeUrl(url) { return /^https?:\/\//i.test(url || '') ? url.replace(/^http:\/\//i, 'https://') : ''; }
  function outLink(href, text, label, lang) {
    var a = el('a', null, text);
    a.href = href;
    a.rel = 'noopener';
    if (ES && lang !== 'es') a.hreflang = 'en';
    if (label) a.setAttribute('aria-label', label);
    return a;
  }
  function todayKey() { return new Date().toLocaleDateString('en-CA', { timeZone: STATE.timezone }).slice(0, 10); }
  function daysUntil(key) {
    return Math.round((Date.parse(key + 'T12:00:00Z') - Date.parse(todayKey() + 'T12:00:00Z')) / 864e5);
  }
  function longDate(key, year) {
    var opts = { month: 'long', day: 'numeric' };
    if (year) opts.year = 'numeric';
    return new Date(key + 'T12:00:00').toLocaleDateString(LOCALE, opts);
  }
  // FEMA titles most declarations just "Wildfires"; without a hand-kept name,
  // add the one place it covers so two cards don't read the same.
  function name(d) {
    if (d.name) return (ES && d.name_es) || d.name;
    var areas = d.ia_areas.length ? d.ia_areas : d.pa_areas;
    return d.title + (areas.length === 1 ? ': ' + areas[0] : '');
  }
  function isOpen(d) { return d.ia_open && (!d.ia_deadline || d.ia_deadline >= todayKey()); }

  function icsLink(d) {
    var day = d.ia_deadline.replace(/-/g, '');
    var next = new Date(d.ia_deadline + 'T12:00:00Z');
    next.setUTCDate(next.getUTCDate() + 1);
    var esc = function (s) { return String(s || '').replace(/([\\;,])/g, '\\$1').replace(/\n/g, '\\n'); };
    var lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//' + STATE.site + '//EN', 'BEGIN:VEVENT', 'UID:fema-' + d.number + '-ia@' + STATE.site.toLowerCase(),
      'DTSTART;VALUE=DATE:' + day, 'DTEND;VALUE=DATE:' + next.toISOString().slice(0, 10).replace(/-/g, ''),
      'SUMMARY:' + esc('Last day to apply for FEMA help: ' + (d.name || d.title + ' (' + d.ia_areas.join(', ') + ')')),
      'URL:https://www.disasterassistance.gov/', 'END:VEVENT', 'END:VCALENDAR'];
    return 'data:text/calendar;charset=utf-8,' + encodeURIComponent(lines.join('\r\n'));
  }

  function incident(d) {
    if (!d.incident_begin) return '';
    var end = d.incident_end && d.incident_end !== d.incident_begin ? S.to + longDate(d.incident_end, true) : '';
    return S.incident + longDate(d.incident_begin, !end) + end;
  }

  function openCard(d) {
    var art = el('article', 'event');
    var what = el('div', 'what');
    var tags = el('div', 'tag-row');
    if (d.ia_deadline) tags.appendChild(el('span', 'tag' + (daysUntil(d.ia_deadline) <= 14 ? ' open' : ''), S.daysLeft(daysUntil(d.ia_deadline))));
    tags.appendChild(el('span', 'tag topic', (d.kind === 'EM' ? S.emergency : S.major) + ' · ' + d.id));
    what.appendChild(tags);
    var h = el('h3', null, name(d));
    if (ES && !(d.name && d.name_es)) h.lang = 'en';
    what.appendChild(h);
    what.appendChild(el('p', 'meta', (d.ia_deadline ? S.applyBy + longDate(d.ia_deadline, true) : S.noDeadline) +
      ' · ' + S.declared + longDate(d.declared, true)));
    if (incident(d)) what.appendChild(el('p', null, incident(d)));
    what.appendChild(el('p', null, S.who + d.ia_areas.join(', ') + '.'));

    var actions = el('div', 'actions');
    actions.appendChild(outLink('https://www.disasterassistance.gov/', S.apply, S.apply + ': ' + name(d), 'es'));
    actions.appendChild(outLink(safeUrl(d.url), S.fema, S.fema + ': ' + d.id));
    if (d.ia_deadline) {
      var cal = el('a', null, S.addCal);
      cal.href = icsLink(d);
      cal.download = STATE.site.toLowerCase() + '-fema-deadline.ics';
      cal.setAttribute('aria-label', S.addCal + ': ' + name(d));
      actions.appendChild(cal);
    }
    what.appendChild(actions);

    if ((d.centers || []).length) {
      what.appendChild(el('h4', 'sub', S.centers));
      what.appendChild(el('p', 'meta', S.centersNote));
      var ul = el('ul', 'plain');
      d.centers.forEach(function (c) {
        var li = el('li');
        li.appendChild(el('strong', null, c.name));
        li.appendChild(document.createTextNode(' · ' + c.address + '. ' + ((ES && c.hours_es) || c.hours || '')));
        var src = safeUrl(c.source);
        if (src) { li.appendChild(document.createTextNode(' ')); li.appendChild(outLink(src, S.source)); }
        ul.appendChild(li);
      });
      what.appendChild(ul);
    }
    if ((d.local || []).length) {
      what.appendChild(el('h4', 'sub', S.local));
      var ul2 = el('ul', 'plain');
      d.local.forEach(function (l) {
        var u = safeUrl(l.url);
        if (!u) return;
        var li = el('li');
        li.appendChild(outLink(u, l.title));
        var note = (ES && l.note_es) || l.note;
        if (note) li.appendChild(document.createTextNode(': ' + note));
        ul2.appendChild(li);
      });
      what.appendChild(ul2);
    }
    art.appendChild(what);
    return art;
  }

  function recentItem(d) {
    var li = el('li');
    var u = safeUrl(d.url);
    var label = name(d) + ' (' + d.id + ')';
    if (u) li.appendChild(outLink(u, label)); else li.appendChild(el('strong', null, label));
    var bits = [S.declared + longDate(d.declared, true)];
    if (d.ia_areas.length && d.ia_deadline) bits.push(S.closed + longDate(d.ia_deadline, true));
    else if (d.pa_areas.length) bits.push(S.pa + d.pa_areas.join(', '));
    li.appendChild(document.createTextNode('. ' + bits.join('. ') + '.'));
    return li;
  }

  function render(data) {
    var all = (data && data.declarations) || [];
    var open = all.filter(isOpen);
    var box = $('open');
    box.textContent = '';
    if (!open.length) box.appendChild(el('p', 'empty', S.none));
    open.forEach(function (d) { box.appendChild(openCard(d)); });

    var rest = all.filter(function (d) { return !isOpen(d); });
    var ul = $('recent');
    ul.textContent = '';
    if (!rest.length) ul.appendChild(el('li', null, S.recentNone));
    rest.forEach(function (d) { ul.appendChild(recentItem(d)); });

    if (data && data.generated) {
      $('updated').textContent = S.refreshed + new Date(data.generated).toLocaleDateString(LOCALE, { month: 'long', day: 'numeric', year: 'numeric' }) + '.';
    }
  }

  fetch(BASE + 'data/disasters.json').then(function (r) {
    if (!r.ok) throw new Error(r.status);
    return r.json();
  }).then(render).catch(function () {
  var STATE = window.CIVICS || { site: 'Civics', state: '', timezone: 'America/Los_Angeles' };  // state.js
    var box = $('open');
    box.textContent = '';
    box.appendChild(el('p', 'empty', S.failed));
  });
})();
