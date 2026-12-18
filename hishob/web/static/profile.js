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
  document.getElementById("target").addEventListener("submit", (ev) => {
    ev.preventDefault();
    run("/profile/target", {amount: num(String(new FormData(ev.target).get("amount") || ""))});
  });
  document.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-delete]");
    if (b) run(`/profile/items/${Number(b.dataset.delete)}/delete`, {});
  });
})();
