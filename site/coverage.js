/* Coverage page (shared by the Civics sites): lists the calendars the nightly run reads, from
   data/status.json, grouped by county, plus counties with links only. */
(function () {
  'use strict';
  // Pages under es/ set <html lang="es" data-base="../">: Spanish wording, data one folder up.
  var ES = (document.documentElement.lang || '').slice(0, 2) === 'es';
  var BASE = document.documentElement.getAttribute('data-base') || '';
  var STATE = window.CIVICS || {};  // state.js, written by the page builder
  var $ = function (id) { return document.getElementById(id); };
  function el(tag, cls, text) { var n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; }
  function day(iso) {
    var d = new Date(iso);
    return isNaN(d) ? '' : d.toLocaleDateString(ES ? 'es-US' : 'en-US', { month: 'short', day: 'numeric', timeZone: 'America/Los_Angeles' });
  }
  Promise.all([
    fetch(BASE + 'data/status.json').then(function (r) { return r.json(); }),
    fetch(BASE + 'data/local.json').then(function (r) { return r.json(); }).catch(function () { return {}; })
  ]).then(function (res) {
    var all = res[0].sources || [], local = res[1] || {};
    // Sources whose sites ask automated readers to stay out are listed as
    // links to their own agenda pages, not counted as calendars we read.
    var sources = all.filter(function (s) { return s.state !== 'link'; });
    var by = {};
    all.forEach(function (s) { (by[s.county || 'Statewide'] = by[s.county || 'Statewide'] || []).push(s); });
    var counties = Object.keys(local.counties || {}).sort();
    var withData = counties.filter(function (c) { return (by[c] || []).some(function (s) { return s.state !== 'link'; }); }).length;
    $('cov-summary').textContent = ES
      ? sources.length + ' calendarios públicos leídos cada noche, que cubren ' + withData +
        ' de los ' + counties.length + ' condados de ' + STATE.state + ', además de la Legislatura estatal. Última lectura: ' + day(res[0].generated) + '.'
      : sources.length + ' public calendars read every night, covering ' + withData +
        ' of ' + STATE.state + '’s ' + counties.length + ' counties, plus the ' + STATE.state + ' Legislature. Last run ' + day(res[0].generated) + '.';
    var list = $('cov-list');
    ['Statewide'].concat(counties).forEach(function (c) {
      var rows = by[c] || [];
      var read = rows.filter(function (s) { return s.state !== 'link'; }).length, linked = rows.length - read;
      var box = el('details', 'card cov');
      var sum = ES
        ? el('summary', null, (c === 'Statewide' ? 'Todo el estado' : 'Condado de ' + c) + ' · ' +
          (read ? read + (read === 1 ? ' calendario' : ' calendarios') : 'solo enlaces') +
          (read && linked ? ', ' + linked + (linked === 1 ? ' enlace' : ' enlaces') : ''))
        : el('summary', null, (c === 'Statewide' ? 'Statewide' : c + ' County') + ' · ' +
          (read ? read + (read === 1 ? ' calendar' : ' calendars') : 'links only') +
          (read && linked ? ', ' + linked + (linked === 1 ? ' link' : ' links') : ''));
      box.appendChild(sum);
      if (!rows.length) {
        var info = (local.counties || {})[c] || {};
        box.appendChild(el('p', null, ES ? 'Todavía no podemos leer los calendarios de reuniones de este condado.' : 'We can’t read this county’s meeting calendars yet.'));
        var href = info.meetings || info.site;
        if (href) {
          var a = el('a', 'link', ES ? 'Reuniones y agendas del condado de ' + c + ' (en inglés)' : c + ' County meetings and agendas');
          a.href = href; a.rel = 'noopener';
          if (ES) a.hreflang = 'en';
          box.appendChild(a);
        }
      } else {
        var ul = el('ul', 'cov-rows');
        rows.sort(function (a, b) { return a.name.localeCompare(b.name); }).forEach(function (s) {
          var li = el('li');
          var name = el('a', null, s.name); name.href = s.homepage || '#'; name.rel = 'noopener';
          li.appendChild(name);
          if (ES) name.hreflang = 'en';
          var ok = s.state === 'ok' || s.state === 'quiet';
          if (s.state === 'link') {
            li.appendChild(el('span', 'cov-state', ES
              ? ' · su sitio pide a lectores automáticos que no copien sus reuniones, así que enlazamos a su propia página de agendas'
              : ' · its site asks automated readers not to copy its meetings, so we link to its own agenda page'));
            ul.appendChild(li);
            return;
          }
          li.appendChild(el('span', 'cov-state' + (ok ? '' : ' warn'),
            ES
              ? (ok ? ' · leído el ' + day(s.last_success || s.checked) + (s.state === 'quiet' ? ', sin reuniones en este momento' : '') : ' · sin respuesta desde el ' + day(s.failing_since || s.checked) + '; mostramos lo que tenía antes')
              : (ok ? ' · read ' + day(s.last_success || s.checked) + (s.state === 'quiet' ? ', no meetings listed right now' : '') : ' · couldn’t reach since ' + day(s.failing_since || s.checked) + '; showing what it listed before')));
          var why = ES ? (s.coverage_note_es || s.coverage_note) : s.coverage_note;
          if (why) li.appendChild(el('span', 'cov-state', '. ' + why.replace(/\.$/, '') + '.'));
          ul.appendChild(li);
        });
        box.appendChild(ul);
      }
      list.appendChild(box);
    });
  }).catch(function () { $('cov-summary').textContent = ES ? 'No se pudo cargar la cobertura. Inténtelo más tarde.' : 'Coverage could not be loaded. Please try again later.'; });
})();
