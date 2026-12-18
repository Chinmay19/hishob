// B4 profile page: add and delete items, set the investing target. DOM text is set with textContent only.
(() => {
  const token = document.querySelector('meta[name="csrf-token"]').content;
  const toast = (lines) => {
    const t = document.getElementById("toast");
    t.replaceChildren(...lines.map((l) => { const d = document.createElement("div"); d.textContent = l; return d; }));
    t.hidden = false;
  };
  async function post(url, body) {
    const res = await fetch(url, {method: "POST", headers: {"X-CSRF-Token": token, "Content-Type": "application/json"}, body: JSON.stringify(body)});
    let out = {};
    try { out = await res.json(); } catch (_) { /* no body */ }
    if (!res.ok) throw new Error(typeof out.detail === "string" ? out.detail : "Check the fields: something is not valid.");
    return out;
  }
  const num = (v) => (v.trim() === "" ? null : v.trim().replace(",", "."));
  const int = (v) => (v.trim() === "" ? null : Number(v));
  async function run(url, body) {
    try { const out = await post(url, body); sessionStorage.setItem("hishob.profile.msg", JSON.stringify(out.lines)); location.reload(); }
    catch (e) { toast([e.message]); }
  }
  const msg = sessionStorage.getItem("hishob.profile.msg");
  if (msg) { sessionStorage.removeItem("hishob.profile.msg"); toast(JSON.parse(msg)); }

  document.getElementById("additem").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const f = new FormData(ev.target);
    const g = (k) => String(f.get(k) || "");
    run("/profile/items", {type: g("type"), name: g("name"), pattern: g("pattern"), category: g("category"), kind: g("kind"),
      amount: num(g("amount")), tolerance_pct: Number(g("tolerance_pct") || 10), day_from: int(g("day_from")), day_to: int(g("day_to")),
      account: g("account")});
  });
  // what each type of item means, in words: the form used to ask for a bare "Name"
  const TYPES = {
    income: {hint: "Your salary or another regular income. Name who pays you, e.g. your employer, not yourself.",
             name: "Who pays you", eg: "e.g. Acme BV", cat: "e.g. Salary", kind: "income", list: "payers"},
    transfer: {hint: "Money you move to savings or between your own accounts: it is not spending.",
               name: "What it is", eg: "e.g. Savings top-up", cat: "e.g. Savings", kind: "transfer", list: "payees"},
    person: {hint: "Someone you pay regularly. They are added to your people, so trips and shared costs can name them.",
             name: "Who you pay", eg: "e.g. Landlord", cat: "e.g. Rent", kind: "spending", list: "payees"},
  };
  const item = document.getElementById("additem");
  function retype() {
    const t = TYPES[item.elements.type.value];
    document.getElementById("itemhint").textContent = t.hint;
    document.getElementById("namelabel").textContent = t.name;
    item.elements.name.placeholder = t.eg;
    item.elements.category.placeholder = t.cat;
    item.elements.kind.value = t.kind;
    document.getElementById("itempattern").setAttribute("list", t.list);
  }
  item.elements.type.addEventListener("change", retype);
  retype();
  document.getElementById("itempattern").addEventListener("change", (ev) => {     // picked a bank name: a good first guess for the name
    if (!item.elements.name.value.trim()) item.elements.name.value = ev.target.value;
  });
  document.getElementById("target").addEventListener("submit", (ev) => {
    ev.preventDefault();
    run("/profile/target", {amount: num(String(new FormData(ev.target).get("amount") || ""))});
  });
  document.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-delete]");
    if (b) run(`/profile/items/${Number(b.dataset.delete)}/delete`, {});
    const d = ev.target.closest("[data-split-delete]");
    if (d) run(`/splits/${Number(d.dataset.splitDelete)}/delete`, {});
    const a = ev.target.closest("[data-adjust]");
    if (a) openAdjust(a);
  });

  // ---- split transfers
  const split = document.getElementById("addsplit");
  if (split) split.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const f = new FormData(split);
    const g = (k) => String(f.get(k) || "").trim();
    const val = (row, n) => String(row.querySelector(`[name="${n}"]`).value || "").trim();
    const parts = [];
    for (const row of split.querySelectorAll("[data-part]")) {
      if (!val(row, "pname") && !val(row, "pvalue") && !val(row, "pcat")) continue;     // an empty row is skipped
      parts.push({name: val(row, "pname"), value: val(row, "pvalue").replace(",", "."), unit: val(row, "punit"),
                  kind: val(row, "pkind"), category: val(row, "pcat")});
    }
    const rest = split.querySelector("[data-rest]");
    parts.push({name: val(rest, "pname"), unit: "rest", kind: val(rest, "pkind"), category: val(rest, "pcat")});
    run("/splits", {name: g("name"), pattern: g("pattern"), account: g("account"), currency: g("currency"),
      rate: g("rate").replace(",", "."), rate_from: g("rate_from"), parts});
  });
  for (const form of document.querySelectorAll("[data-rate]")) form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const f = new FormData(form);
    run(`/splits/${Number(form.dataset.rate)}/rates`, {rate: String(f.get("rate") || "").trim().replace(",", "."),
      rate_from: String(f.get("rate_from") || "")});
  });

  const adj = document.getElementById("adjust");
  let adjId = 0, adjPaid = 0, adjMeta = [];
  const cents = (v) => Math.round(parseFloat(String(v).replace(",", ".")) * 100);
  function adjRest() {                                  // the last part takes the rest, so the total always matches
    const inputs = [...adj.querySelectorAll("#adjparts input")];
    const fixed = inputs.slice(0, -1).reduce((t, i) => t + (cents(i.value) || 0), 0);
    inputs[inputs.length - 1].value = ((adjPaid - fixed) / 100).toFixed(2);
  }
  function openAdjust(b) {
    adjId = Number(b.dataset.adjust); adjPaid = cents(b.dataset.paid);
    const names = JSON.parse(b.dataset.names), amounts = JSON.parse(b.dataset.parts);
    adjMeta = names.map((n, i) => ({name: n, kind: JSON.parse(b.dataset.kinds)[i], category: JSON.parse(b.dataset.cats)[i]}));
    document.getElementById("adjwhat").textContent = `${b.dataset.date} · paid €${(adjPaid / 100).toFixed(2)}`;
    const box = document.getElementById("adjparts");
    box.replaceChildren(...adjMeta.map((m, i) => {
      const l = document.createElement("label");
      l.append(`${m.name} (€)`);
      const inp = document.createElement("input");
      inp.type = "text"; inp.inputMode = "decimal"; inp.value = amounts[i] || "";
      if (i === adjMeta.length - 1) inp.readOnly = true; else inp.addEventListener("input", adjRest);
      l.append(inp);
      return l;
    }));
    adjRest();
    document.getElementById("adjreset").hidden = b.dataset.byhand !== "1";
    document.getElementById("adjerr").textContent = "";
    adj.showModal();
  }
  async function adjSend(parts) {
    try { const out = await post(`/splits/txn/${adjId}`, {parts}); sessionStorage.setItem("hishob.profile.msg", JSON.stringify(out.lines)); location.reload(); }
    catch (e) { document.getElementById("adjerr").textContent = e.message; }
  }
  if (adj) {
    document.getElementById("adjsave").addEventListener("click", () => {
      const inputs = [...adj.querySelectorAll("#adjparts input")];
      adjSend(adjMeta.map((m, i) => ({...m, amount: inputs[i].value.trim().replace(",", ".")})));
    });
    document.getElementById("adjreset").addEventListener("click", () => adjSend(null));
  }
})();
