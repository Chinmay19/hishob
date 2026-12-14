// Sends each dropped CSV to /imports/upload (raw body), one after another, and lists the per-file result.
(() => {
  const drop = document.getElementById("drop");
  const picker = document.getElementById("picker");
  const list = document.getElementById("results");
  const token = document.querySelector('meta[name="csrf-token"]').content;

  const li = (cls, text) => {
    const el = document.createElement("li");
    el.className = cls;
    el.textContent = text;            // textContent only: file names and messages are never parsed as HTML
    list.prepend(el);
    return el;
  };

  async function send(file) {
    const row = li("pending", `${file.name}: importing…`);
    try {
      const res = await fetch("/imports/upload", {
        method: "POST",
        headers: {"X-CSRF-Token": token, "X-Filename": encodeURIComponent(file.name), "Content-Type": "text/csv"},
        body: file,
      });
      if (!res.ok) {
        let msg = res.statusText;
        try { msg = (await res.json()).detail || msg; } catch (_) { /* keep statusText */ }
        row.className = "bad"; row.textContent = `${file.name}: ${msg}`;
        return;
      }
      const out = await res.json();
      if (out.unrecognised || !out.files.length) {
        row.className = "bad"; row.textContent = `${file.name}: format not recognised (supported: ABN AMRO, bunq, Amex exports)`;
        return;
      }
      const f = out.files[0];
      const note = f.seen_before && !f.new ? "already imported, nothing new" : `${f.new} new, ${f.duplicates} already stored`;
      let text = `${file.name}: ${f.source}, ${f.rows} rows: ${note}`;
      if (f.relinked) text += `, ${f.relinked} re-linked`;
      if (out.unmapped_accounts.length) text += `. Account numbers not in .env (last 4): ${out.unmapped_accounts.join(", ")}`;
      row.className = out.unmapped_accounts.length ? "warn" : "ok"; row.textContent = text;
    } catch (err) {
      row.className = "bad"; row.textContent = `${file.name}: upload failed`;
    }
  }

  async function handle(files) {
    for (const file of files) await send(file);
    if (files.length) setTimeout(() => location.reload(), 1500);
  }

  drop.addEventListener("click", () => picker.click());
  drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); picker.click(); } });
  picker.addEventListener("change", () => handle([...picker.files]));
  ["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => handle([...e.dataTransfer.files]));
})();
