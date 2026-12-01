// Зміна статусу кандидата: вікно з коментарем за бажанням (і датою для співбесіди), спільне для списку, дошки й картки.
(function () {
  "use strict";
  var CRM = (window.CRM = window.CRM || {});
  var dialog = document.getElementById("stage-dialog");
  if (!dialog) return;

  var comment = dialog.querySelector("#stage-dialog-comment");
  var dateField = dialog.querySelector("[data-stage-date-field]");
  var date = dialog.querySelector("#stage-dialog-date");
  var target = dialog.querySelector("[data-stage-target]");

  // opts: {candidate, stageLabel, stageCss, needDate}. Повертає {comment, interview_at} або null, якщо скасували.
  CRM.askStageChange = function (opts) {
    return new Promise(function (resolve) {
      dialog.querySelector("[data-stage-candidate]").textContent = opts.candidate || "";
      target.textContent = opts.stageLabel || "";
      target.className = "badge " + (opts.stageCss || "");
      comment.value = "";
      date.value = "";
      dateField.hidden = !opts.needDate;
      date.required = !!opts.needDate;
      dialog.returnValue = "";
      dialog.addEventListener("close", function onClose() {
        dialog.removeEventListener("close", onClose);
        var text = comment.value.trim();
        if (dialog.returnValue !== "ok" || (opts.needDate && !date.value)) return resolve(null);
        resolve({ comment: text, interview_at: opts.needDate ? date.value : "" });
      });
      dialog.showModal();
      (opts.needDate ? date : comment).focus();
    });
  };

  // Ctrl+Enter / Cmd+Enter у полі коментаря — зберегти, не тягнучись до кнопки.
  comment.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      dialog.querySelector('button[value="ok"]').click();
    }
  });

  function setHidden(form, name, value) {
    var input = form.querySelector('input[type="hidden"][name="' + name + '"]');
    if (!input) {
      input = document.createElement("input");
      input.type = "hidden";
      input.name = name;
      form.appendChild(input);
    }
    input.value = value;
  }

  function submitWith(form, result) {
    if (result.comment) setHidden(form, "comment", result.comment);
    if (result.interview_at) setHidden(form, "interview_at", result.interview_at);
    form.submit();
  }

  // Вигляд «Список»: статус у таблиці зберігається після підтвердження у вікні.
  document.querySelectorAll("select[data-stage-change]").forEach(function (select) {
    var initial = select.value;
    select.addEventListener("change", function () {
      var option = select.options[select.selectedIndex];
      CRM.askStageChange({
        candidate: select.getAttribute("data-candidate"),
        stageLabel: option.textContent,
        stageCss: option.getAttribute("data-css"),
        needDate: select.value === "interview" && !select.getAttribute("data-has-interview"),
      }).then(function (result) {
        if (!result) { select.value = initial; return; }
        submitWith(select.form, result);
      });
    });
  });

  // Картка кандидата: кнопки швидкого результату дзвінка.
  document.querySelectorAll("form[data-stage-quick]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      CRM.askStageChange({
        candidate: form.getAttribute("data-candidate"),
        stageLabel: form.getAttribute("data-stage-label"),
        stageCss: form.getAttribute("data-css"),
        needDate: form.getAttribute("data-need-date") === "1",
      }).then(function (result) {
        if (result) submitWith(form, result);
      });
    });
  });
})();
