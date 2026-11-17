// ScholarTrace page helpers: save review checks immediately, confirm deletes.
(function () {
  "use strict";

  function setProgress(progress) {
    var el = document.getElementById("review-progress");
    if (!el) return;
    el.textContent = "已檢查 " + progress.checked + "／" + progress.total + " 項";
    el.className = "progress progress-" + progress.status;
    var label = document.getElementById("review-label");
    if (label) label.textContent = progress.label;
  }

  var review = document.getElementById("review");
  if (review) {
    review.addEventListener("change", function (event) {
      var box = event.target;
      if (!box.classList.contains("review-toggle")) return;
      var url = "/records/" + review.dataset.record + "/review-items/" + box.dataset.item;
      box.disabled = true;
      fetch(url, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", "Accept": "application/json" },
        body: JSON.stringify({ expected_version: Number(review.dataset.version), checked: box.checked })
      }).then(function (response) {
        return response.json().then(function (data) { return { ok: response.ok, status: response.status, data: data }; });
      }).then(function (result) {
        box.disabled = false;
        if (!result.ok) {
          box.checked = !box.checked;
          alert(result.status === 409 ? "記錄已被修改，頁面將重新載入。" : (result.data.message || "保存失敗"));
          if (result.status === 409) window.location.reload();
          return;
        }
        review.dataset.version = result.data.record.version;
        setProgress(result.data.record.review_progress);
      }).catch(function () {
        box.disabled = false;
        box.checked = !box.checked;
        alert("無法連接本機服務，勾選未保存。");
      });
    });
  }

  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!window.confirm(form.dataset.confirm)) event.preventDefault();
    });
  });

  document.querySelectorAll("button[data-busy]").forEach(function (button) {
    button.form.addEventListener("submit", function () {
      setTimeout(function () { button.disabled = true; button.textContent = button.dataset.busy; }, 0);
    });
  });

  // Dim activities the user does not adopt; clear the suggested scope on partial.
  document.querySelectorAll(".activity").forEach(function (card) {
    var adopt = card.querySelector(".adopt input");
    var sync = function () { card.classList.toggle("skipped", !adopt.checked); };
    adopt.addEventListener("change", sync);
    sync();
    card.querySelectorAll(".extent input").forEach(function (radio) {
      radio.addEventListener("change", function () {
        var scope = card.querySelector("input[data-suggested]");
        if (radio.value === "partial" && radio.checked && scope.value === scope.dataset.suggested) {
          scope.value = "";
          scope.focus();
        }
      });
    });
  });
})();
