// Interactive charts: an instant tooltip for anything with data-tip (mouse and keyboard), data-href marks that open a
// page, legend buttons that switch a series off and on, the month picker, and the per-day filter of the month view.
// All text goes in with textContent; no inline script or style attribute is needed (the CSP allows neither).
(() => {
  const tip = document.createElement("div");
  tip.className = "tip"; tip.hidden = true; tip.setAttribute("role", "tooltip");
  document.body.append(tip);

  function place(x, y) {
    const w = tip.offsetWidth, h = tip.offsetHeight;
    tip.style.left = Math.min(Math.max(8, x + 14), innerWidth - w - 8) + "px";
    tip.style.top = (y - h - 12 < 8 ? y + 18 : y - h - 12) + "px";
  }
  function show(el, x, y) { tip.textContent = el.dataset.tip; tip.hidden = false; place(x, y); }
  const hide = () => { tip.hidden = true; };

  document.addEventListener("pointerover", (e) => { const t = e.target.closest("[data-tip]"); if (t) show(t, e.clientX, e.clientY); });
  document.addEventListener("pointermove", (e) => { if (!tip.hidden) place(e.clientX, e.clientY); });
  document.addEventListener("pointerout", (e) => { const t = e.target.closest("[data-tip]"); if (t && !t.contains(e.relatedTarget)) hide(); });
  document.addEventListener("focusin", (e) => {
    const t = e.target.closest("[data-tip]");
    if (!t) return;
    const r = t.getBoundingClientRect();
    show(t, r.left + r.width / 2, r.top);
  });
  document.addEventListener("focusout", hide);
  addEventListener("scroll", hide, true);

  // the month view: a click on a day lists only that day's payments; again (or "show all") lists them all
  function pickDay(bar) {
    const list = document.getElementById("daylist"), head = document.getElementById("dayhead"), all = document.getElementById("dayall");
    const chart = document.querySelector(".chart.daily");
    const on = bar && bar.getAttribute("aria-pressed") !== "true";
    document.querySelectorAll(".dbar").forEach((b) => b.setAttribute("aria-pressed", String(on && b === bar)));
    if (chart) chart.classList.toggle("picked", !!on);
    if (!list) return;
    let n = 0;
    for (const li of list.children) { const show = !on || li.dataset.day === bar.dataset.day; li.hidden = !show; n += show ? 1 : 0; }
    head.textContent = on ? `${bar.dataset.tip.split(":")[0]}: ${n} payment${n === 1 ? "" : "s"}` : head.dataset.all;
    all.hidden = !on;
  }
  const MARK = "[data-href], .dbar[data-day]";        // the payment rows carry data-day too, but only the bars filter
  function activate(el, e) {
    if (e.target.closest("a")) return;            // a real link inside the row does its own thing
    if (el.matches(".dbar")) return pickDay(el);
    location.href = el.dataset.href;
  }
  document.addEventListener("click", (e) => {
    if (e.target.closest("#dayall")) return pickDay(null);
    const el = e.target.closest(MARK);
    if (el) activate(el, e);
    const s = e.target.closest("button[data-series]");
    if (s) {
      const on = s.getAttribute("aria-pressed") !== "false";
      s.setAttribute("aria-pressed", String(!on));
      s.closest(".card").classList.toggle("hide-" + s.dataset.series, on);
    }
  });
  document.addEventListener("keydown", (e) => {
    if ((e.key === "Enter" || e.key === " ") && e.target.matches(MARK)) { e.preventDefault(); activate(e.target, e); }
    if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && !(e.altKey || e.metaKey || e.ctrlKey || e.shiftKey) && !e.target.closest("input, select, textarea, .dbar, dialog")) {
      const a = document.querySelector(`.monthbar a[data-key="${e.key}"]`);       // ← → step through the months
      if (a) location.href = a.href;
    }
  });
  document.addEventListener("change", (e) => { if (e.target.matches("select[data-autosubmit]")) e.target.form.requestSubmit(); });
})();
