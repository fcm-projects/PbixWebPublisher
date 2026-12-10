/* Comportamiento del portal: estado en vivo, prueba de /health, copiar, pestañas, filtro de errores y menú. */
(function () {
  "use strict";
  var origin = window.location.origin;
  var healthUrl = "/api/v1/health";


  var sessionLabels = { ok: ["ok", "Sesión vigente"], expired: ["error", "Sesión vencida"], error: ["warn", "No se pudo verificar"] };

  function setChip(chip, state, text) { chip.setAttribute("data-state", state); chip.textContent = text; }

  function paintStatus(health) {
    var status = document.querySelector(".status");
    var note = document.getElementById("route-note");
    var sessions = {};
    (health && health.sessions || []).forEach(function (s) { sessions[s.name] = s; });
    if (!health) {
      if (status) { status.setAttribute("data-state", "down"); status.querySelector(".status-text").textContent = "Sin respuesta del servicio"; }
      document.querySelectorAll(".chip").forEach(function (chip) { setChip(chip, "unknown", "Sin datos"); });
      if (note) note.textContent = "No se pudo consultar el estado. Si el problema continúa, avisa a TI.";
      return;
    }
    var ok = health.status === "ok";
    if (status) {
      status.setAttribute("data-state", ok ? "ok" : "degraded");
      status.querySelector(".status-text").textContent = (ok ? "En línea" : "Con avisos") + ", versión " + health.version;
    }
    document.querySelectorAll("[data-version]").forEach(function (el) { el.textContent = health.version; });
    document.querySelectorAll(".chip[data-service]").forEach(function (chip) {
      var pending = health.pendingJobs || 0;
      setChip(chip, ok ? "ok" : "warn", pending ? pending + (pending === 1 ? " trabajo en curso" : " trabajos en curso") : "En línea, sin trabajos en curso");
    });
    document.querySelectorAll(".chip[data-session]").forEach(function (chip) {
      var s = sessions[chip.getAttribute("data-session")];
      if (!s) { setChip(chip, "unknown", "No configurada"); return; }
      var label = sessionLabels[s.status] || ["warn", s.status];
      setChip(chip, label[0], label[1]);
    });
    if (note) {
      var problems = (health.sessions || []).filter(function (s) { return s.status !== "ok"; });
      note.textContent = problems.length
        ? "Atención: " + problems.map(function (s) { return "la sesión «" + s.name + "» requiere ejecutar «pbix " + (s.loginCommand || "login") + "» en el servidor"; }).join("; ") + "."
        : "Todo en orden. Estado leído del servicio a las " + new Date().toLocaleTimeString("es-PE", { hour: "2-digit", minute: "2-digit", hour12: false }) + ".";
    }
  }

  function getHealth() {
    return fetch(healthUrl, { headers: { Accept: "application/json" }, cache: "no-store" })
      .then(function (r) { return r.json().then(function (body) { return { status: r.status, body: body }; }); });
  }

  var route = document.getElementById("route");
  if (route || document.querySelector(".status")) {
    getHealth().then(function (res) {
      paintStatus(res.status === 200 ? res.body : null);
      if (route && res.status === 200) route.classList.add("animate");
    }).catch(function () { paintStatus(null); });
  }

  var probe = document.getElementById("probe");
  if (probe) {
    probe.addEventListener("click", function () {
      var out = document.getElementById("probe-output");
      var line = document.getElementById("probe-line");
      var pre = document.getElementById("probe-json");
      probe.disabled = true; probe.textContent = "Consultando…";
      getHealth().then(function (res) {
        out.hidden = false;
        pre.textContent = "GET " + healthUrl + "\n\n" + JSON.stringify(res.body, null, 2);
        var good = res.status === 200 && res.body.status === "ok";
        line.className = "result-line " + (good ? "ok" : "fail");
        line.textContent = good ? "Respondió 200: el servicio está en línea y sus sesiones vigentes." : "Respondió " + res.status + ". Revisa el detalle o avisa a TI.";
        paintStatus(res.status === 200 ? res.body : null);
      }).catch(function () {
        out.hidden = false; line.className = "result-line fail";
        line.textContent = "No hubo respuesta. Comprueba tu conexión o la VPN.";
        pre.textContent = "";
      }).then(function () { probe.disabled = false; probe.textContent = "Consultar el estado otra vez"; });
    });
  }

  document.addEventListener("click", function (event) {
    var button = event.target.closest(".copy");
    if (!button) return;
    var pre = button.parentElement.querySelector("pre");
    var text = pre ? pre.innerText : "";
    if (pre && pre.hasAttribute("data-copy-origin")) text = text.split("<dirección de esta página>").join(origin);
    var done = function () { button.textContent = "Copiado"; setTimeout(function () { button.textContent = "Copiar"; }, 1600); };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done);
    } else {
      var area = document.createElement("textarea");
      area.value = text; area.setAttribute("readonly", ""); area.style.position = "fixed"; area.style.opacity = "0";
      document.body.appendChild(area); area.select();
      try { document.execCommand("copy"); done(); } finally { document.body.removeChild(area); }
    }
  });

  document.querySelectorAll("[data-tabs]").forEach(function (group) {
    var tabs = Array.prototype.slice.call(group.querySelectorAll('[role="tab"]'));
    function select(tab) {
      tabs.forEach(function (t) {
        var on = t === tab;
        t.setAttribute("aria-selected", on ? "true" : "false");
        t.tabIndex = on ? 0 : -1;
        document.getElementById(t.getAttribute("aria-controls")).hidden = !on;
      });
      tab.focus();
    }
    tabs.forEach(function (tab, i) {
      tab.addEventListener("click", function () { select(tab); });
      tab.addEventListener("keydown", function (e) {
        if (e.key === "ArrowRight") select(tabs[(i + 1) % tabs.length]);
        if (e.key === "ArrowLeft") select(tabs[(i - 1 + tabs.length) % tabs.length]);
      });
    });
  });

  var filter = document.getElementById("error-filter");
  if (filter) {
    var rows = Array.prototype.slice.call(document.querySelectorAll("#error-table tbody tr:not(.empty-row)"));
    var empty = document.querySelector("#error-table .empty-row");
    var count = document.getElementById("error-count");
    var normalize = function (s) { return s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase(); };
    var apply = function () {
      var q = normalize(filter.value.trim());
      var shown = 0;
      rows.forEach(function (row) { var hit = !q || normalize(row.textContent).indexOf(q) !== -1; row.hidden = !hit; if (hit) shown++; });
      empty.hidden = shown !== 0;
      count.textContent = q ? shown + (shown === 1 ? " resultado" : " resultados") : "";
    };
    filter.addEventListener("input", apply);
  }

  var toggle = document.querySelector(".menu-toggle");
  if (toggle) {
    toggle.addEventListener("click", function () {
      var nav = document.getElementById("nav");
      var open = nav.classList.toggle("open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
  }
})();

/* Diagrama de arquitectura: detalle al pasar el cursor o seleccionar, recorrido paso a paso y resaltado por tecnología. */
(function () {
  "use strict";
  var map = document.getElementById("arch-map");
  if (!map) return;
  var svgNs = "http://www.w3.org/2000/svg";
  var wires = map.querySelector(".arch-wires");
  var nodes = Array.prototype.slice.call(map.querySelectorAll(".arch-node"));
  var stepLabel = document.getElementById("arch-step");
  var title = document.getElementById("arch-panel-title");
  var content = document.getElementById("arch-content");
  var playButton = document.querySelector('[data-arch="play"]');
  var playLabel = playButton.querySelector(".play-label");
  var panel = document.querySelector(".arch-panel");
  var narrow = window.matchMedia("(max-width: 760px)");
  var calm = window.matchMedia("(prefers-reduced-motion: reduce)");
  var current = 0, timer = null, segments = [], markers = [];
  var stepMs = 2800;

  function show(index) {
    current = Math.max(0, Math.min(nodes.length - 1, index));
    nodes.forEach(function (node, i) {
      node.classList.toggle("is-active", i === current);
      node.classList.toggle("is-done", i < current);
    });
    segments.forEach(function (path, i) {
      path.classList.toggle("is-done", i < current);
      path.classList.toggle("is-next", i === current);
      markers[i].classList.toggle("is-done", i < current);
    });
    var node = nodes[current];
    stepLabel.textContent = "Paso " + (current + 1) + " de " + nodes.length;
    title.textContent = node.querySelector(".n-title").textContent;
    content.innerHTML = node.querySelector(".node-detail").innerHTML;
  }

  function stop(label) {
    if (timer) { clearInterval(timer); timer = null; }
    playLabel.textContent = label || "Recorrer una publicación";
    playButton.setAttribute("aria-pressed", "false");
  }

  function play() {
    if (timer) { stop("Continuar el recorrido"); return; }
    if (current >= nodes.length - 1) show(0);
    playLabel.textContent = "Pausar";
    playButton.setAttribute("aria-pressed", "true");
    timer = setInterval(function () {
      if (current >= nodes.length - 1) { stop("Volver a recorrer"); return; }
      show(current + 1);
    }, stepMs);
  }

  function box(el, origin) {
    var r = el.getBoundingClientRect();
    return { left: r.left - origin.left, right: r.right - origin.left, top: r.top - origin.top, bottom: r.bottom - origin.top,
      cx: (r.left + r.right) / 2 - origin.left, cy: (r.top + r.bottom) / 2 - origin.top };
  }

  function drawWires() {
    var origin = map.getBoundingClientRect();
    wires.setAttribute("viewBox", "0 0 " + origin.width + " " + origin.height);
    while (wires.firstChild) wires.removeChild(wires.firstChild);
    segments = []; markers = [];
    for (var i = 0; i < nodes.length - 1; i++) {
      var a = box(nodes[i].querySelector(".node-btn"), origin), b = box(nodes[i + 1].querySelector(".node-btn"), origin);
      var d, end;
      if (b.left < a.right && b.right > a.left) {
        var x = (Math.max(a.left, b.left) + Math.min(a.right, b.right)) / 2;
        d = "M" + x + " " + a.bottom + " V" + b.top;
        end = [x, b.top];
      } else {
        var mx = (a.right + b.left) / 2;
        d = "M" + a.right + " " + a.cy + " H" + mx + " V" + b.cy + " H" + b.left;
        end = [b.left, b.cy];
      }
      var path = document.createElementNS(svgNs, "path");
      path.setAttribute("d", d);
      var dot = document.createElementNS(svgNs, "circle");
      dot.setAttribute("cx", end[0]); dot.setAttribute("cy", end[1]); dot.setAttribute("r", "3.5");
      wires.appendChild(path); wires.appendChild(dot);
      segments.push(path); markers.push(dot);
    }
    show(current);
  }

  nodes.forEach(function (node, i) {
    var button = node.querySelector(".node-btn");
    button.addEventListener("mouseenter", function () { if (!timer) show(i); });
    button.addEventListener("focus", function () { stop(); show(i); });
    button.addEventListener("click", function () {
      stop(); show(i);
      if (narrow.matches) panel.scrollIntoView({ behavior: calm.matches ? "auto" : "smooth", block: "start" });
    });
    button.addEventListener("keydown", function (event) {
      var move = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
      if (!move) return;
      event.preventDefault();
      var target = nodes[Math.max(0, Math.min(nodes.length - 1, i + move))];
      target.querySelector(".node-btn").focus();
    });
  });
  playButton.addEventListener("click", play);
  document.querySelector('[data-arch="prev"]').addEventListener("click", function () { stop(); show(current - 1); });
  document.querySelector('[data-arch="next"]').addEventListener("click", function () { stop(); show(current + 1); });

  document.querySelectorAll(".goto[data-goto]").forEach(function (link) {
    link.setAttribute("aria-label", "Ver la pieza " + link.textContent + " en el diagrama");
    link.addEventListener("click", function () {
      stop(); show(Number(link.getAttribute("data-goto")) - 1);
      map.scrollIntoView({ behavior: calm.matches ? "auto" : "smooth", block: "center" });
    });
  });
  document.addEventListener("siteprofile", drawWires);

  drawWires();
  if (window.ResizeObserver) new ResizeObserver(drawWires).observe(map);
  else window.addEventListener("resize", drawWires);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(drawWires);
})();

/* Datos de la instalación: las páginas no traen nombres propios; se completan con /docs/site.json. */
(function () {
  "use strict";
  fetch("/docs/site.json", { cache: "no-store" })
    .then(function (response) { return response.ok ? response.json() : {}; })
    .catch(function () { return {}; })
    .then(function (profile) {
      document.querySelectorAll("[data-site]").forEach(function (el) {
        var missing = false;
        var text = el.getAttribute("data-site").replace(/\{(\w+)\}/g, function (match, key) {
          if (!profile[key]) { missing = true; return match; }
          return profile[key];
        });
        if (!missing) el.textContent = text;
      });
      document.dispatchEvent(new CustomEvent("siteprofile"));
    });
})();

/* Capas del código: detalle de módulos al pasar el cursor o seleccionar. */
(function () {
  "use strict";
  var panel = document.getElementById("layer-panel");
  if (!panel) return;
  var buttons = Array.prototype.slice.call(document.querySelectorAll(".layer[data-layer]"));
  var selected = "domain";
  function render(name) {
    var template = document.querySelector('template[data-layer-detail="' + name + '"]');
    panel.innerHTML = "";
    panel.appendChild(template.content.cloneNode(true));
  }
  function select(name) {
    selected = name;
    buttons.forEach(function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-layer") === name)); });
    render(name);
  }
  buttons.forEach(function (button) {
    var name = button.getAttribute("data-layer");
    button.addEventListener("click", function () { select(name); });
    button.addEventListener("focus", function () { select(name); });
    button.addEventListener("mouseenter", function () { render(name); });
    button.addEventListener("mouseleave", function () { render(selected); });
  });
  select(selected);
})();
