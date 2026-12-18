// B3: mark transactions one-off. Delegated clicks, so buttons in a refreshed <main> keep working. textContent only.
(() => {
  const token = document.querySelector('meta[name="csrf-token"]').content;
  const $ = (id) => document.getElementById(id);
  const dlg = $("oneoff");
  if (!dlg) return;
  let ids = [];

  async function send(one_off) {
    $("oneofferr").textContent = "";
    const res = await fetch("/oneoffs", {method: "POST", headers: {"X-CSRF-Token": token, "Content-Type": "application/json"},
      body: JSON.stringify({txn_ids: ids, one_off, note: $("oneoffnote").value, event: $("oneoffevent").value})});
    let out = {};
    try { out = await res.json(); } catch (_) { /* no body */ }
    if (!res.ok) { $("oneofferr").textContent = typeof out.detail === "string" ? out.detail : "That did not work."; return; }
    dlg.close();
    location.reload();                                  // every number on the page depends on it
  }

  document.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-oneoff]");
    if (!b) return;
    ids = b.dataset.oneoff.split(",").map(Number);
    $("oneoffwhat").textContent = b.dataset.label || "";
    $("oneoffevent").value = b.dataset.event || "";
    $("oneoffnote").value = b.dataset.note || "";
    $("oneoffclear").hidden = b.dataset.flagged !== "1";
    $("oneoffsave").textContent = b.dataset.flagged === "1" ? "Save" : "Mark one-off";
    dlg.showModal();
  });
  $("oneoffsave").addEventListener("click", () => send(true));
  $("oneoffclear").addEventListener("click", () => send(false));
})();
