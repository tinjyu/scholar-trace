// Evaluation panel helpers: run dialog, share links, JSON blocks, progress polling.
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

  // --- "New evaluation" dialog ------------------------------------------------------
  document.querySelectorAll("[data-dialog-open]").forEach(function (btn) {
    var dialog = document.getElementById(btn.dataset.dialogOpen);
    if (!dialog || typeof dialog.showModal !== "function") return;
    btn.addEventListener("click", function () { dialog.showModal(); });
    if (dialog.dataset.open || window.location.hash === "#" + dialog.id) dialog.showModal();
  });
  document.querySelectorAll("dialog [data-dialog-close]").forEach(function (btn) {
    btn.addEventListener("click", function () { btn.closest("dialog").close(); });
  });
  document.querySelectorAll("dialog").forEach(function (dialog) {
    dialog.addEventListener("click", function (e) { if (e.target === dialog) dialog.close(); });
  });

  // --- Copy a shareable link -----------------------------------------------------------
  function copyText(text, done) {
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done);
      return;
    }
    var area = document.createElement("textarea");
    area.value = text; document.body.appendChild(area); area.select();
    try { document.execCommand("copy"); done(); } catch (err) { /* ignore */ }
    document.body.removeChild(area);
  }
  document.querySelectorAll("[data-copy-link]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var url = btn.dataset.copyLink || window.location.href.split("#")[0];
      copyText(url, function () { if (window.ST) window.ST.toast(t("link_copied"), { type: "success", timeout: 1800 }); });
    });
  });

  // --- Long system prompt: two lines, then "expand" ------------------------------------
  document.querySelectorAll("[data-unclamp]").forEach(function (btn) {
    var box = btn.previousElementSibling;
    var less = btn.textContent;
    btn.addEventListener("click", function () {
      var open = box.classList.toggle("is-open");
      btn.textContent = open ? t("collapse") : less;
    });
  });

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
      copyText(target.textContent, function () { if (window.ST) window.ST.toast(t("copied"), { type: "success", timeout: 1800 }); });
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
