// ScholarTrace front-end helpers. Public API on window.ST:
//   ST.t(key, vars)            UI string in the current script (html[data-script]); see DICT
//   ST.toast(message, opts)    opts: {type: success|danger|warning|info, title, timeout}
//   ST.fetchJSON(url, opts)    opts: {method, body}; resolves {ok, status, data}
//   ST.setTheme(light|dark|system)
// Page behaviours below are driven by data attributes and stable class names.
(function () {
  "use strict";

  var root = document.documentElement;
  var strings = {};
  try { strings = JSON.parse(document.getElementById("st-i18n").textContent); } catch (e) { strings = {}; }

  // Strings the script inserts at runtime. <script> contents are not converted by the
  // server, so each string carries both scripts; falls back to #st-i18n, then the key.
  var DICT = {
    close: { hans: "关闭", hant: "關閉" },
    saved: { hans: "已保存", hant: "已儲存" },
    save_failed: { hans: "保存失败", hant: "儲存失敗" },
    progress: { hans: "已检查 {checked}／{total} 项", hant: "已檢查 {checked}／{total} 項" },
    conflict: { hans: "记录已被其他操作修改，即将重新加载页面。", hant: "記錄已被其他操作修改，即將重新載入頁面。" },
    offline: { hans: "无法连接本机服务，勾选未保存。", hant: "無法連線本機服務，勾選未儲存。" },
    confirm_default: { hans: "确定执行此操作？", hant: "確定執行此操作？" },
    theme_light: { hans: "已切换到亮色", hant: "已切換到亮色" },
    theme_dark: { hans: "已切换到暗色", hant: "已切換到暗色" },
    theme_system: { hans: "主题跟随系统", hant: "主題跟隨系統" },
    copied: { hans: "已复制到剪贴板", hant: "已複製到剪貼簿" },
    copy_failed: { hans: "复制失败，请手动选中文字复制。", hant: "複製失敗，請手動選取文字複製。" },
    review_done: { hans: "这条记录已核查完。", hant: "這條記錄已核查完。" }
  };

  function script() { return root.dataset.script === "hant" ? "hant" : "hans"; }

  function t(key, vars) {
    var text = (DICT[key] && DICT[key][script()]) || strings[key] || key;
    Object.keys(vars || {}).forEach(function (name) { text = text.split("{" + name + "}").join(vars[name]); });
    return text;
  }

  function icon(name) {
    var ns = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(ns, "svg");
    svg.setAttribute("class", "icon");
    var use = document.createElementNS(ns, "use");
    use.setAttribute("href", "#i-" + name);
    svg.appendChild(use);
    return svg;
  }

  // --- Toasts ---------------------------------------------------------------
  var ICONS = { success: "check-circle", danger: "x-circle", warning: "alert", info: "info" };

  function dismiss(el) {
    if (!el || el.classList.contains("leaving")) return;
    el.classList.add("leaving");
    setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 220);
  }

  function wireToast(el, timeout) {
    var close = el.querySelector(".close");
    if (close) close.addEventListener("click", function () { dismiss(el); });
    if (timeout) setTimeout(function () { dismiss(el); }, timeout);
  }

  function toast(message, opts) {
    opts = opts || {};
    var type = opts.type || "success";
    var region = document.getElementById("toasts");
    if (!region) return null;
    var el = document.createElement("div");
    el.className = "toast toast-" + type;
    el.setAttribute("role", type === "danger" ? "alert" : "status");
    el.appendChild(icon(ICONS[type] || "info"));
    var body = document.createElement("div");
    if (opts.title) {
      var strong = document.createElement("strong");
      strong.textContent = opts.title;
      body.appendChild(strong);
      var sub = document.createElement("div");
      sub.className = "subtle";
      sub.textContent = message;
      body.appendChild(sub);
    } else {
      body.textContent = message;
    }
    el.appendChild(body);
    var close = document.createElement("button");
    close.type = "button";
    close.className = "close";
    close.setAttribute("aria-label", t("close"));
    close.appendChild(icon("x"));
    el.appendChild(close);
    region.appendChild(el);
    wireToast(el, opts.timeout === undefined ? 4000 : opts.timeout);
    return el;
  }

  document.querySelectorAll(".toast[data-autohide]").forEach(function (el) { wireToast(el, 5000); });

  // --- fetch wrapper -------------------------------------------------------
  function cookie(name) {
    var match = document.cookie.match(new RegExp("(?:^|; )" + name + "=([^;]*)"));
    return match ? decodeURIComponent(match[1]) : "";
  }

  function fetchJSON(url, opts) {
    opts = opts || {};
    var headers = { "Accept": "application/json" };
    var init = { method: opts.method || "GET", headers: headers, credentials: "same-origin" };
    if (opts.body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    if (init.method !== "GET") headers["X-CSRFToken"] = cookie("csrftoken");
    return fetch(url, init).then(function (response) {
      return response.text().then(function (text) {
        var data = {};
        try { data = text ? JSON.parse(text) : {}; } catch (e) { data = {}; }
        return { ok: response.ok, status: response.status, data: data };
      });
    });
  }

  // --- Theme ---------------------------------------------------------------
  function syncThemeButtons() {
    document.querySelectorAll("[data-theme-set]").forEach(function (button) {
      button.setAttribute("aria-pressed", String(button.dataset.themeSet === root.dataset.theme));
    });
  }

  function setTheme(theme) {
    root.dataset.theme = theme;
    document.cookie = "st_theme=" + theme + "; path=/; max-age=31536000; samesite=lax";
    syncThemeButtons();
  }

  document.querySelectorAll("[data-theme-set]").forEach(function (button) {
    button.addEventListener("click", function () {
      setTheme(button.dataset.themeSet);
      toast(t("theme_" + button.dataset.themeSet), { type: "info", timeout: 1600 });
    });
  });
  syncThemeButtons();

  // --- Mobile navigation ---------------------------------------------------
  var app = document.getElementById("app");
  var navToggle = document.querySelector("[data-nav-toggle]");
  if (navToggle && app) {
    navToggle.addEventListener("click", function () { app.classList.toggle("nav-open"); });
    app.addEventListener("click", function (event) {
      if (app.classList.contains("nav-open") && !event.target.closest(".sidebar, [data-nav-toggle]")) {
        app.classList.remove("nav-open");
      }
    });
  }

  // Links that open a <details> section (e.g. the record edit form) before jumping to it.
  document.querySelectorAll("[data-open-details]").forEach(function (link) {
    link.addEventListener("click", function () {
      var target = document.getElementById(link.dataset.openDetails);
      if (target) target.open = true;
    });
  });
  if (location.hash) {
    var hashed = document.getElementById(location.hash.slice(1));
    if (hashed && hashed.tagName === "DETAILS") hashed.open = true;
  }

  // Whole-row links: clicking anywhere on tr[data-href] opens it, unless the click hit a control
  // or the user is selecting text. Ctrl/Cmd/middle click opens a new tab like a normal link.
  document.querySelectorAll("tr[data-href]").forEach(function (row) {
    function open(event) {
      if (event.target.closest("a, button, input, select, textarea, label")) return;
      if (String(window.getSelection())) return;
      if (event.ctrlKey || event.metaKey || event.button === 1) window.open(row.dataset.href, "_blank");
      else window.location.href = row.dataset.href;
    }
    row.addEventListener("click", open);
    row.addEventListener("auxclick", function (event) { if (event.button === 1) open(event); });
  });

  // Copy buttons: [data-copy="#element-id"] copies that element's text.
  document.querySelectorAll("[data-copy]").forEach(function (button) {
    button.addEventListener("click", function () {
      var source = document.querySelector(button.dataset.copy);
      if (!source) return;
      var text = source.value !== undefined ? source.value : source.textContent;
      var done = function () { toast(t("copied"), { timeout: 2000 }); };
      var fallback = function () {
        var area = document.createElement("textarea");
        area.value = text;
        area.style.position = "fixed";
        area.style.opacity = "0";
        document.body.appendChild(area);
        area.select();
        var ok = false;
        try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
        document.body.removeChild(area);
        if (ok) done(); else toast(t("copy_failed"), { type: "danger" });
      };
      if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done, fallback);
      else fallback();
    });
  });

  window.ST = { t: t, toast: toast, fetchJSON: fetchJSON, setTheme: setTheme, icon: icon };

  // --- Confirm dialogs and busy buttons ---------------------------------------
  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!window.confirm(form.dataset.confirm || t("confirm_default"))) event.preventDefault();
    });
  });

  document.querySelectorAll("button[data-busy]").forEach(function (button) {
    if (!button.form) return;
    button.form.addEventListener("submit", function (event) {
      if (event.defaultPrevented) return;
      setTimeout(function () {
        button.disabled = true;
        button.classList.add("is-loading");
        var label = button.querySelector("[data-label]") || button;
        label.textContent = button.dataset.busy;
      }, 0);
    });
  });

  // --- Review checklist: save each check immediately -------------------------
  function setProgress(progress) {
    document.querySelectorAll("[data-review-progress]").forEach(function (el) {
      el.dataset.status = progress.status;
      var pct = progress.total ? Math.round(progress.checked * 100 / progress.total) : 0;
      var fill = el.querySelector(".progress-fill");
      if (fill) fill.style.width = pct + "%";
      if (el.classList.contains("ring")) {
        el.style.setProperty("--p", pct);
        el.dataset.label = progress.checked + "/" + progress.total;
      }
      var text = el.querySelector(".progress-text");
      if (text) text.textContent = progress.checked + " / " + progress.total;
    });
    document.querySelectorAll("[data-when-done]").forEach(function (el) {
      el.hidden = (progress.status === "completed") !== (el.dataset.whenDone === "yes");
    });
    var summary = document.getElementById("review-progress");
    if (summary) summary.textContent = t("progress", progress);
    var label = document.getElementById("review-label");
    if (label) {
      label.textContent = progress.label;
      label.className = label.className.replace(/review-\w+/, "review-" + progress.status);
    }
  }

  var review = document.getElementById("review");
  if (review) {
    review.addEventListener("change", function (event) {
      var box = event.target;
      if (!box.classList.contains("review-toggle")) return;
      var item = box.closest(".check-item");
      var url = "/records/" + review.dataset.record + "/review-items/" + box.dataset.item;
      box.disabled = true;
      fetchJSON(url, { method: "PATCH", body: { expected_version: Number(review.dataset.version), checked: box.checked } })
        .then(function (result) {
          box.disabled = false;
          if (!result.ok) {
            box.checked = !box.checked;
            if (result.status === 409) {
              toast(t("conflict"), { type: "warning", timeout: 0 });
              setTimeout(function () { window.location.reload(); }, 1500);
            } else {
              toast(result.data.message || t("save_failed"), { type: "danger", title: t("save_failed") });
            }
            return;
          }
          review.dataset.version = result.data.record.version;
          if (item) item.classList.toggle("is-checked", box.checked);
          setProgress(result.data.record.review_progress);
          var progress = result.data.record.review_progress;
          var message = progress.status === "completed" ? t("review_done") : t("progress", progress);
          toast(message, { title: t("saved"), timeout: 2200 });
        })
        .catch(function () {
          box.disabled = false;
          box.checked = !box.checked;
          toast(t("offline"), { type: "danger" });
        });
    });
    review.addEventListener("click", function (event) {
      var toggle = event.target.closest("[data-edit-toggle]");
      if (!toggle) return;
      var item = toggle.closest(".check-item");
      if (!item) return;
      item.classList.toggle("editing");
      var input = item.querySelector(".check-edit input[name=text]");
      if (item.classList.contains("editing") && input) input.focus();
    });
  }
})();
