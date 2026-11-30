// Налаштування колонок дошки: порядок (перетягування або стрілки), показ, нова колонка без перезавантаження.
(function () {
  "use strict";
  var list = document.querySelector("[data-column-list]");
  if (!list) return;
  var dragged = null;

  list.addEventListener("click", function (event) {
    var button = event.target.closest("[data-move]");
    if (!button) return;
    var row = button.closest(".column-row");
    if (button.getAttribute("data-move") === "up" && row.previousElementSibling) {
      list.insertBefore(row, row.previousElementSibling);
    } else if (button.getAttribute("data-move") === "down" && row.nextElementSibling) {
      list.insertBefore(row.nextElementSibling, row);
    }
    button.focus();
  });

  list.addEventListener("change", function (event) {
    if (event.target.name === "columns") {
      event.target.closest(".column-row").classList.toggle("off", !event.target.checked);
    }
  });

  list.addEventListener("dragstart", function (event) {
    var row = event.target.closest && event.target.closest(".column-row");
    // Не перехоплюємо виділення тексту в полях «Змінити».
    if (!row || event.target.closest("input, select, textarea, details[open] .column-edit-body")) return;
    dragged = row;
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", row.getAttribute("data-key") || "");
    requestAnimationFrame(function () { row.classList.add("dragging"); });
  });

  list.addEventListener("dragover", function (event) {
    if (!dragged) return;
    event.preventDefault();
    var row = event.target.closest(".column-row");
    if (!row || row === dragged) return;
    var box = row.getBoundingClientRect();
    var after = event.clientY > box.top + box.height / 2;
    list.insertBefore(dragged, after ? row.nextElementSibling : row);
  });

  list.addEventListener("dragend", function () {
    if (dragged) dragged.classList.remove("dragging");
    dragged = null;
  });
  list.addEventListener("drop", function (event) { event.preventDefault(); });

  // Підтвердження для видалення колонки чи вигляду.
  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!window.confirm(form.getAttribute("data-confirm"))) event.preventDefault();
    });
  });

  // Нова колонка: зберігаємо одразу й додаємо в список (увімкненою), не втрачаючи вже змінений порядок.
  var addForm = document.querySelector("form[data-add-column]");
  var rowTemplate = document.getElementById("column-row-template");
  if (addForm && rowTemplate) {
    var errorBox = addForm.querySelector("[data-add-error]");
    addForm.addEventListener("submit", function (event) {
      event.preventDefault();
      errorBox.hidden = true;
      fetch(addForm.action, {
        method: "POST",
        body: new FormData(addForm),
        credentials: "same-origin",
        headers: { "X-Requested-With": "fetch" },
      })
        .then(function (response) {
          return response.json().catch(function () { return {}; }).then(function (data) {
            if (!response.ok || !data.ok) throw new Error(data.error || "Не вдалося додати колонку.");
            return data;
          });
        })
        .then(function (data) {
          var row = rowTemplate.content.firstElementChild.cloneNode(true);
          row.setAttribute("data-key", data.key);
          row.querySelector("input").value = data.key;
          row.querySelector(".board-dot").classList.add(data.css);
          row.querySelector(".column-name").textContent = data.label;
          row.querySelector(".column-kind").textContent = data.kind_label + " · власна";
          // Колонки «в роботі» — перед першою закритою, закриті — в кінець.
          var closedKinds = ["hired", "dropped"];
          var firstClosed = closedKinds.indexOf(data.kind) === -1
            ? Array.prototype.find.call(list.children, function (li) { return li.getAttribute("data-closed") === "1"; })
            : null;
          list.insertBefore(row, firstClosed || null);
          row.classList.add("just-added");
          row.scrollIntoView({ block: "nearest", behavior: "smooth" });
          addForm.reset();
        })
        .catch(function (error) {
          errorBox.textContent = error.message;
          errorBox.hidden = false;
        });
    });
  }
})();
