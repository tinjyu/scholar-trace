// Evaluation panel helpers: matrix tooltips, run form, JSON blocks, progress polling.
// UI strings are hidden text nodes in #eval-i18n (<span data-k="key">), so the
// server-side Simplified/Traditional conversion applies to them.
(function () {
  "use strict";

  var strings = {};
  document.querySelectorAll("#eval-i18n [data-k]").forEach(function (el) { strings[el.dataset.k] = el.textContent; });
  function t(key, vars) {
    var text = strings[key] || key;
    Object.keys(vars || {}).forEach(function (k) { text = text.split("{" + k + "}").join(vars[k]); });
    return text;
  }

  // --- Matrix cell tooltip (fixed position, so table overflow does not clip it) ---
  var tip = null;
  function showTip(anchor) {
    var src = anchor.parentNode.querySelector(".cell-tip");
    if (!src) return;
    if (!tip) {
      tip = document.createElement("div");
      tip.className = "eval-tooltip";
      tip.setAttribute("role", "tooltip");
      document.body.appendChild(tip);
    }
    tip.innerHTML = src.innerHTML;
    tip.hidden = false;
    var r = anchor.getBoundingClientRect();
    var w = tip.offsetWidth, h = tip.offsetHeight;
    var left = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), window.innerWidth - w - 8);
    var top = r.bottom + 8;
    if (top + h > window.innerHeight - 8) top = r.top - h - 8;
    tip.style.left = left + "px";
    tip.style.top = Math.max(8, top) + "px";
  }
  function hideTip() { if (tip) tip.hidden = true; }
  document.querySelectorAll("[data-tip]").forEach(function (el) {
    el.addEventListener("mouseenter", function () { showTip(el); });
    el.addEventListener("focus", function () { showTip(el); });
    el.addEventListener("mouseleave", hideTip);
    el.addEventListener("blur", hideTip);
  });
  window.addEventListener("scroll", hideTip, { passive: true });

  // --- Run form ----------------------------------------------------------------
  var form = document.getElementById("eval-form");
  if (form) {
    var boxes = form.querySelectorAll("input[name=cases]");
    var repeat = form.querySelector("input[name=repeat]");
    var submit = form.querySelector("button[type=submit]");
    var summary = document.getElementById("eval-form-summary");
    var picked = document.getElementById("eval-picked");
    var realWarn = document.getElementById("eval-real-warning");
    var update = function () {
      var n = 0;
      boxes.forEach(function (b) { if (b.checked) n += 1; });
      var times = Math.max(0, parseInt(repeat.value, 10) || 0);
      if (picked) picked.textContent = t("picked", { n: n, total: boxes.length });
      if (summary) summary.textContent = n ? t("summary", { n: n, r: times, total: n * times }) : t("none_picked");
      var mode = form.querySelector("input[name=mode]:checked");
      var real = mode && mode.value === "real";
      if (realWarn) realWarn.hidden = !real;
      if (submit && !submit.dataset.locked) submit.disabled = n === 0 || times < 1 || (real && !!realWarn);
    };
    form.querySelectorAll("[data-pick]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        boxes.forEach(function (b) {
          b.checked = btn.dataset.pick === "all" ? true : btn.dataset.pick === "none" ? false : !b.checked;
        });
        update();
      });
    });
    form.addEventListener("change", update);
    form.addEventListener("input", update);
    update();
  }

  // --- JSON code blocks: highlight tokens (text itself is unchanged) and copy ---
  function esc(s) { return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }
  document.querySelectorAll("pre.json").forEach(function (pre) {
    var text = pre.textContent;
    if (text.length > 200000) return;
    var re = /("(?:\\u[a-fA-F0-9]{4}|\\[^u]|[^\\"])*")(\s*:)?|\b(true|false|null)\b|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/g;
    var out = "", last = 0, m;
    while ((m = re.exec(text))) {
      out += esc(text.slice(last, m.index));
      if (m[1]) out += '<span class="' + (m[2] ? "j-key" : "j-str") + '">' + esc(m[1]) + "</span>" + (m[2] || "");
      else if (m[3]) out += '<span class="j-lit">' + m[3] + "</span>";
      else out += '<span class="j-num">' + m[4] + "</span>";
      last = re.lastIndex;
    }
    pre.innerHTML = out + esc(text.slice(last));
  });
  document.querySelectorAll("[data-copy]").forEach(function (btn) {
    btn.addEventListener("click", function (e) {
      e.preventDefault();
      var target = document.getElementById(btn.dataset.copy);
      if (!target) return;
      var done = function () { if (window.ST) window.ST.toast(t("copied"), { type: "success", timeout: 1800 }); };
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(target.textContent).then(done);
      } else {
        var area = document.createElement("textarea");
        area.value = target.textContent; document.body.appendChild(area); area.select();
        try { document.execCommand("copy"); done(); } catch (err) { /* ignore */ }
        document.body.removeChild(area);
      }
    });
  });
  document.querySelectorAll("[data-expand]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var open = btn.dataset.expand === "open";
      document.querySelectorAll(btn.dataset.target).forEach(function (d) { d.open = open; });
    });
  });

  // --- Progress page --------------------------------------------------------------
  var box = document.getElementById("eval-progress");
  if (!box || box.dataset.running !== "true") return;
  var list = document.getElementById("eval-results");
  var shown = list ? list.querySelectorAll("li").length : 0;
  // Elapsed seconds come from the server, so browser/server time zones do not matter.
  var elapsed = parseInt(box.dataset.elapsed, 10);
  var started = Date.now() - (elapsed >= 0 ? elapsed * 1000 : 0);

  function resultItem(r) {
    var li = document.createElement("li");
    li.className = "check " + (r.passed ? "ok" : "fail") + " is-new";
    var pill = document.createElement("span");
    pill.className = "cell-pill " + (r.passed ? "cell-pass" : "cell-fail");
    pill.textContent = r.passed ? "PASS" : "FAIL";
    var name = document.createElement("span");
    name.className = "mono result-name";
    name.textContent = r.case_id + "#" + r.run + " " + (r.passed ? "PASS" : "FAIL");
    var sec = document.createElement("span");
    sec.className = "subtle tabular result-sec";
    sec.textContent = r.seconds + "s";
    li.appendChild(pill); li.appendChild(name); li.appendChild(sec);
    return li;
  }
  function setText(id, text) { var el = document.getElementById(id); if (el) el.textContent = text; }

  function render(job) {
    var pct = job.total ? (job.done * 100 / job.total) : 0;
    var fill = document.getElementById("eval-fill");
    if (fill) fill.style.width = pct.toFixed(1) + "%";
    setText("eval-count", job.done + "/" + job.total);
    setText("eval-pct", Math.round(pct) + "%");
    setText("eval-passed", job.passed);
    setText("eval-failed", job.done - job.passed);
    if (list) {
      job.results.slice(shown).forEach(function (r) {
        list.insertBefore(resultItem(r), list.firstChild);
        var cell = document.querySelector('[data-cell="' + r.case_id + "#" + r.run + '"]');
        if (cell) {
          cell.className = "cell-pill " + (r.passed ? "cell-pass" : "cell-fail");
          cell.textContent = r.passed ? "PASS" : "FAIL";
        }
      });
      shown = job.results.length;
      var empty = document.getElementById("eval-results-empty");
      if (empty) empty.hidden = shown > 0;
    }
    var state = document.getElementById("eval-state");
    if (job.running) return true;
    var bar = document.getElementById("eval-bar");
    if (job.report) {
      if (bar) bar.dataset.status = "completed";
      if (state) { state.className = "badge badge-success"; state.textContent = t("done_redirect"); }
      setTimeout(function () {
        window.location.href = box.dataset.report.replace("rollout_00000000_000000", job.report);
      }, 800);
    } else {
      if (bar) bar.dataset.status = "pending";
      if (state) { state.className = "badge badge-danger"; state.textContent = t("failed"); }
      var log = document.getElementById("eval-log");
      if (log) { log.textContent = job.log_tail; }
      var logBox = document.getElementById("eval-log-box");
      if (logBox) logBox.hidden = false;
    }
    return false;
  }
  function tick() {
    var s = Math.floor((Date.now() - started) / 1000);
    setText("eval-elapsed", t("elapsed", { s: s }));
  }
  tick();
  var timer = setInterval(tick, 1000);
  function poll() {
    fetch(box.dataset.status, { headers: { "Accept": "application/json" } })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (data.job && render(data.job)) setTimeout(poll, 2000);
        else clearInterval(timer);
      })
      .catch(function () { setTimeout(poll, 5000); });
  }
  setTimeout(poll, 1500);
})();
