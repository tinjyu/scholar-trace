// Confirmation panel (draft.html): adopt switches, live header badges, rule count,
// partial-adoption scope check and the submit summary. UI strings come from data-* on the form.
(function () {
  "use strict";

  var form = document.getElementById("confirm-form");
  if (!form) return;
  var cards = Array.prototype.slice.call(form.querySelectorAll(".activity"));
  var msg = form.dataset;

  function adopted(card) { return card.querySelector(".adopt input").checked; }
  function extent(card) {
    var radio = card.querySelector(".extent input:checked");
    return radio ? radio.value : "full";
  }
  function selectedText(select) {
    var option = select.options[select.selectedIndex];
    return option ? option.textContent : "";
  }

  function setScopeError(card, text) {
    var field = card.querySelector("[data-scope-field]");
    var note = card.querySelector("[data-scope-error]");
    field.classList.toggle("is-invalid", !!text);
    note.hidden = !text;
    note.textContent = text || "";
    card.querySelector("input[data-suggested]").setAttribute("aria-invalid", text ? "true" : "false");
  }

  // Partial adoption needs a scope that differs from the suggestion (same rule as the server).
  function scopeProblem(card) {
    if (!adopted(card) || extent(card) !== "partial") return "";
    var scope = card.querySelector("input[data-suggested]");
    var value = scope.value.trim();
    return (!value || value === scope.dataset.suggested.trim()) ? msg.msgPartial : "";
  }

  function updateSummary() {
    var count = cards.filter(adopted).length;
    var strong = form.querySelector("[data-adopted-count]");
    if (strong) strong.textContent = count;
    var tail = form.querySelector("[data-summary-tail]");
    if (tail) tail.textContent = count ? msg.tailSome.replace("{n}", count) : msg.tailNone;
  }

  cards.forEach(function (card) {
    var adopt = card.querySelector(".adopt input");
    var summary = card.querySelector("[data-summary]");
    var title = card.querySelector("[data-title]");
    var type = card.querySelector("[data-type]");
    var typeBadge = card.querySelector("[data-type-badge]");
    var mapping = card.querySelector("[data-mapping]");
    var mappingBadge = card.querySelector("[data-mapping-badge]");
    var scope = card.querySelector("input[data-suggested]");

    function syncAdopt() {
      card.classList.toggle("skipped", !adopt.checked);
      if (!adopt.checked) setScopeError(card, "");
      updateSummary();
    }
    adopt.addEventListener("change", syncAdopt);
    syncAdopt();

    summary.addEventListener("input", function () {
      if (summary.value.trim()) title.textContent = summary.value;
      summary.removeAttribute("aria-invalid");
    });
    type.addEventListener("change", function () { typeBadge.textContent = selectedText(type); });
    mapping.addEventListener("change", function () {
      mappingBadge.className = mappingBadge.className.replace(/status-\w+/, "status-" + mapping.value);
      mappingBadge.lastElementChild.textContent = selectedText(mapping);
    });

    function countRules() {
      var count = card.querySelector("[data-rule-count]");
      if (count) count.textContent = card.querySelectorAll('input[name^="rules_"]:checked').length;
      var more = card.querySelector("[data-more-count]");
      if (more) more.textContent = "· " + card.querySelectorAll('.more-rules input[name^="rules_"]').length;
    }
    card.addEventListener("change", function (event) {
      if (event.target.name && event.target.name.indexOf("rules_") === 0) countRules();
    });
    countRules();

    var filter = card.querySelector("[data-rule-filter]");
    if (filter) {
      filter.addEventListener("input", function () {
        var needle = filter.value.trim().toLowerCase();
        card.querySelectorAll(".more-rules .rule-option").forEach(function (option) {
          var text = (option.querySelector(".rule-head").textContent + " " + option.querySelector(".rule-meta").textContent).toLowerCase();
          option.hidden = !!needle && text.indexOf(needle) === -1;
        });
      });
      // Enter in the filter must not submit the whole confirmation.
      filter.addEventListener("keydown", function (event) { if (event.key === "Enter") event.preventDefault(); });
    }

    // Switching to partial clears an untouched suggested scope so the user types the real one.
    card.querySelectorAll(".extent input").forEach(function (radio) {
      radio.addEventListener("change", function () {
        if (radio.value === "partial" && radio.checked && scope.value === scope.dataset.suggested) {
          scope.value = "";
          scope.focus();
        }
        if (radio.value === "full") setScopeError(card, "");
      });
    });
    scope.addEventListener("input", function () {
      if (card.querySelector("[data-scope-field]").classList.contains("is-invalid")) setScopeError(card, scopeProblem(card));
    });
  });

  // Grow textareas to fit the AI's text so nothing is hidden behind a scrollbar.
  function fit(area) {
    area.style.height = "auto";
    area.style.height = (area.scrollHeight + 2) + "px";
  }
  form.querySelectorAll("textarea").forEach(function (area) {
    fit(area);
    area.addEventListener("input", function () { fit(area); });
  });
  // Textareas inside a closed <details> have no height yet; size them when it opens.
  form.querySelectorAll("details.classify").forEach(function (details) {
    details.addEventListener("toggle", function () {
      if (details.open) details.querySelectorAll("textarea").forEach(fit);
    });
  });

  var submitting = false;
  form.addEventListener("submit", function (event) {
    if (submitting) { event.preventDefault(); return; }
    var firstBad = null;
    cards.forEach(function (card) {
      if (!adopted(card)) return;
      var summary = card.querySelector("[data-summary]");
      if (!summary.value.trim()) {
        summary.setAttribute("aria-invalid", "true");
        firstBad = firstBad || summary;
      }
      var problem = scopeProblem(card);
      setScopeError(card, problem);
      if (problem) firstBad = firstBad || card.querySelector("input[data-suggested]");
    });
    if (firstBad) {
      event.preventDefault();
      event.stopImmediatePropagation();
      firstBad.scrollIntoView({ behavior: "smooth", block: "center" });
      firstBad.focus({ preventScroll: true });
      if (window.ST) window.ST.toast(msg.msgCheck, { type: "danger" });
      return;
    }
    if (!cards.some(adopted) && !window.confirm(msg.msgNone)) {
      event.preventDefault();
      event.stopImmediatePropagation();
      return;
    }
    submitting = true;
  }, true);
})();
