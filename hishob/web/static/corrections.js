// Inline category correction: pick a scope, preview what it would change, apply, undo. No full page reload.
(() => {
  const token = document.querySelector('meta[name="csrf-token"]').content;
  const dlg = document.getElementById("fix");
  const $ = (id) => document.getElementById(id);
  const toast = $("toast");
  let ids = [];
  let timer = null;

  async function post(url, body) {
    const res = await fetch(url, {method: "POST", headers: {"X-CSRF-Token": token, "Content-Type": "application/json"}, body: JSON.stringify(body)});
    let data = {};
    try { data = await res.json(); } catch (_) { /* no body */ }
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "That did not work.");
    return data;
  }

  const scope = () => document.querySelector('input[name="scope"]:checked').value;
  const payload = () => {
    const isNew = $("fixcat").value === "__new__";
    return {scope: scope(), category: isNew ? $("newname").value : $("fixcat").value, txn_ids: ids,
            text: $("contains").value, new_kind: $("newkind").value};
  };

  function say(el, text) { el.textContent = text; }  // textContent only: names and merchants are never parsed as HTML

  async function refreshPreview() {
    say($("fixerr"), "");
    const p = $("preview");
    p.replaceChildren();
    const body = payload();
    if (!body.category.trim() || (body.scope === "contains" && body.text.trim().length < 3)) { $("fixapply").disabled = true; return; }
    try {
      const out = await post("/corrections/preview", body);
      $("fixapply").disabled = out.count === 0;
      const head = document.createElement("strong");
      head.className = "pv-head";
      if (out.count === 0) head.textContent = "Nothing would change.";
      else {
        const what = document.createElement("span");
        what.textContent = `Will change ${out.count} transaction${out.count === 1 ? "" : "s"}${out.rows.length < out.count ? " (first " + out.rows.length + " shown)" : ""}`;
        const total = document.createElement("span");     // over every row that would change, not only the ones shown
        const sum = document.createElement("span");
        sum.className = "num";
        sum.textContent = out.total;
        total.append("Total ", sum);
        head.append(what, total);
      }
      const ul = document.createElement("ul");
      for (const r of out.rows) {
        const li = document.createElement("li");
        const text = document.createElement("span");
        text.textContent = `${r.date}  ${r.merchant}: ${r.from} → ${r.to}`;
        const amt = document.createElement("span");
        amt.className = "num";
        amt.textContent = r.amount;
        li.append(text, amt);
        ul.append(li);
      }
      p.append(head, ul);
    } catch (e) { $("fixapply").disabled = true; say($("fixerr"), e.message); }
  }
  const later = () => { clearTimeout(timer); timer = setTimeout(refreshPreview, 200); };

  function open(selected, label, hasName, cpname) {
    ids = selected;
    say($("fixwhat"), label);
    const merchantRadio = document.querySelector('input[name="scope"][value="merchant"]');
    const single = selected.length === 1;
    $("sc-merchant").hidden = !(single && hasName);
    document.querySelector('input[name="scope"][value="contains"]').closest("label").hidden = !single;
    say($("cpname"), single && hasName ? "(" + cpname + ")" : "");
    const radio = single && hasName ? merchantRadio : document.querySelector('input[name="scope"][value="this"]');
    radio.checked = true;
    $("fixcat").selectedIndex = 0; $("newwrap").hidden = true; $("newname").value = ""; $("contains").value = "";
    dlg.showModal();
    refreshPreview();
  }

  async function refreshPage() {
    const html = await (await fetch(location.href, {headers: {"X-Requested-With": "fetch"}})).text();   // a 404 page (emptied category) has a <main> too
    const doc = new DOMParser().parseFromString(html, "text/html");
    const main = doc.querySelector("main");
    if (!main) { location.assign("/"); return; }
    document.querySelector("main").replaceWith(main);
    const fresh = doc.getElementById("fixcat");                 // a category created inline must show up in the dialog
    if (fresh) $("fixcat").replaceChildren(...fresh.children);
    wire();
  }

  function showToast(lines, undoToken) {
    toast.replaceChildren();
    for (const l of lines) { const d = document.createElement("div"); d.textContent = l; toast.append(d); }
    if (undoToken) {
      const b = document.createElement("button");
      b.type = "button"; b.className = "link"; b.textContent = "Undo";
      b.addEventListener("click", async () => {
        try { await post("/corrections/undo", {token: undoToken}); await refreshPage(); showToast(["Undone."], null); }
        catch (e) { showToast([e.message], null); }
      });
      toast.append(b);
    }
    toast.hidden = false;
    clearTimeout(showToast.t);
    showToast.t = setTimeout(() => { toast.hidden = true; }, 15000);
  }

  function wire() {
    const picks = () => [...document.querySelectorAll(".pick:checked")];
    const sync = () => {
      const n = picks().length, bar = $("bulkbar");
      if (!bar) return;
      bar.hidden = n === 0; const hint = $("selhint"); if (hint) hint.hidden = n > 0; say($("bulkcount"), `${n} selected`);
    };
    document.querySelectorAll(".chg").forEach((b) => b.addEventListener("click", () => {
      const tr = b.closest("tr");
      open([Number(tr.dataset.id)], `${tr.dataset.merchant || "Transaction"} · ${tr.dataset.amount}`, tr.dataset.cp === "1", tr.dataset.cpname);
    }));
    document.querySelectorAll(".pick").forEach((c) => c.addEventListener("change", sync));
    const all = $("selall");
    if (all) all.addEventListener("change", () => { document.querySelectorAll(".pick").forEach((c) => { c.checked = all.checked; }); sync(); });
    const go = $("bulkgo");
    if (go) go.addEventListener("click", () => { const rows = picks().map((c) => c.closest("tr")); open(rows.map((r) => Number(r.dataset.id)), `${rows.length} transactions selected`, false, ""); });
  }

  $("fixcat").addEventListener("change", () => { $("newwrap").hidden = $("fixcat").value !== "__new__"; later(); });
  ["newname", "contains"].forEach((i) => $(i).addEventListener("input", later));
  $("newkind").addEventListener("change", later);
  document.querySelectorAll('input[name="scope"]').forEach((r) => r.addEventListener("change", later));
  $("fixcancel").addEventListener("click", () => dlg.close());
  $("fixform").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("fixapply").disabled = true;
    try {
      const out = await post("/corrections/apply", payload());
      dlg.close();
      await refreshPage();
      showToast(out.lines.length ? out.lines : ["Saved."], out.undo);
    } catch (err) { say($("fixerr"), err.message); $("fixapply").disabled = false; }
  });
  wire();
})();
