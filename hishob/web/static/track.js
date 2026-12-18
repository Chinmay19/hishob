// G3: how a transaction counts (event, shared payment, repayment, one-off). Delegated clicks; textContent only.
(() => {
  const token = document.querySelector('meta[name="csrf-token"]').content;
  const $ = (id) => document.getElementById(id);
  const dlg = $("track");
  if (!dlg) return;
  let ids = [], paid = 0, dir = "out", category = "";
  const mode = () => document.querySelector('input[name="trmode"]:checked').value;
  const money = (x) => (x < 0 ? "-" : "") + "€" + Math.abs(x).toLocaleString("en", {minimumFractionDigits: 2, maximumFractionDigits: 2});

  function summary() {                                  // what the choice means, in euros, before saving
    const m = mode();
    let mine = null;
    if (m === "split") { const n = parseInt($("trpeople").value, 10); if (n >= 2) mine = Math.round(paid / n * 100) / 100; }
    if (m === "amount") { const v = parseFloat($("tramount").value.replace(",", ".")); if (!Number.isNaN(v)) mine = v; }
    $("trsum").textContent = mine === null ? "" : `Your share ${money(mine)} · ${money(paid - mine)} owed to you`;
  }

  async function save() {
    $("trerr").textContent = "";
    const m = dir === "out" ? mode() : "all";
    const body = {txn_ids: ids, event: $("trevent").value, note: $("trnote").value, one_off: $("troneoff").checked,
                  repayment: dir === "in" && $("trrepay").checked, share: m,
                  category: $("trcatwrap").hidden || $("trcat").value.trim().toLowerCase() === category.toLowerCase() ? "" : $("trcat").value.trim(), people: m === "split" ? parseInt($("trpeople").value, 10) || 0 : 0};
    if (m === "amount") {
      const raw = $("tramount").value.trim().replace(",", ".");
      if (!/^\d+(\.\d{1,2})?$/.test(raw)) { $("trerr").textContent = "Type your share as an amount, e.g. 200 or 199.50."; return; }
      body.share_amount = raw;
    }
    const res = await fetch("/track", {method: "POST", headers: {"X-CSRF-Token": token, "Content-Type": "application/json"}, body: JSON.stringify(body)});
    let out = {};
    try { out = await res.json(); } catch (_) { /* no body */ }
    if (!res.ok) { $("trerr").textContent = typeof out.detail === "string" ? out.detail : "That did not work."; return; }
    dlg.close();
    location.reload();                                  // every number on the page depends on it
  }

  document.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-track]");
    if (!b) return;
    ids = b.dataset.track.split(",").map(Number);
    dir = b.dataset.dir; paid = parseFloat(b.dataset.paid) || 0;
    $("trwhat").textContent = b.dataset.label || "";
    $("trevent").value = b.dataset.event || "";
    $("trnote").value = b.dataset.note || "";
    $("troneoff").checked = b.dataset.oneoff === "1";
    $("trmore").open = b.dataset.oneoff === "1";        // tucked away unless it is (or is about to be) a one-off
    category = b.dataset.category || "";
    $("trcat").value = category;
    $("trcatwrap").hidden = b.dataset.split === "1" || ids.length !== 1;   // a split payment's parts carry the categories
    $("trrepay").checked = b.dataset.repayment === "1";
    $("trshare").hidden = dir !== "out";
    $("trrepaywrap").hidden = dir !== "in";
    const share = b.dataset.share;
    document.querySelector(`input[name="trmode"][value="${share ? "amount" : "all"}"]`).checked = true;
    $("tramount").value = share || ""; $("trpeople").value = 2;
    summary();
    dlg.showModal();
  });
  for (const el of [$("trpeople"), $("tramount")]) el.addEventListener("input", summary);
  for (const r of document.querySelectorAll('input[name="trmode"]')) r.addEventListener("change", summary);
  $("trpeople").addEventListener("focus", () => { document.querySelector('input[name="trmode"][value="split"]').checked = true; summary(); });
  $("tramount").addEventListener("focus", () => { document.querySelector('input[name="trmode"][value="amount"]').checked = true; summary(); });
  $("trsave").addEventListener("click", save);
})();
