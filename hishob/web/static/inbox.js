// B2 inbox: a keyboard-driven queue built from /inbox/items. DOM is built with textContent only.
(() => {
  const token = document.querySelector('meta[name="csrf-token"]').content;
  const $ = (id) => document.getElementById(id);
  // skip: this browser session; later: kept. Only salted SHA-256 hashes of the item keys are stored (no merchant names in
  // plain text; the random salt stops precomputed lookups), and entries whose item has left the queue are pruned.
  const SALT = localStorage.getItem("hishob.inbox.salt") || (() => {
    const s = [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");
    localStorage.setItem("hishob.inbox.salt", s); return s; })();
  const SKIP = "hishob.inbox.skip", LATER = "hishob.inbox.later";
  const load = (store, k) => new Set(JSON.parse(store.getItem(k) || "[]"));
  const save = (store, k, set) => store.setItem(k, JSON.stringify([...set]));
  async function hash(text) {
    const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(SALT + "|" + text));
    return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
  }
  const KINDS = {"uncategorised": "Uncategorised", "unclear-income": "Unclear income",
                 "ambiguous-transfer": "Large bank transfer: to a person, your own account, or a purchase?"};
  let data = {items: [], pairs: [], categories: {}};
  let current = null;
  let toastTimer = null;

  async function post(url, body) {
    const res = await fetch(url, {method: "POST", headers: {"X-CSRF-Token": token, "Content-Type": "application/json"}, body: JSON.stringify(body)});
    let out = {};
    try { out = await res.json(); } catch (_) { /* no body */ }
    if (!res.ok) throw new Error(typeof out.detail === "string" ? out.detail : "That did not work.");
    return out;
  }

  function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }

  function toast(lines, undo) {
    const t = $("toast");
    t.replaceChildren(...lines.map((l) => el("div", "", l)));
    if (undo) {
      const b = el("button", "link", "Undo"); b.type = "button";
      b.addEventListener("click", async () => {
        try { await post("/corrections/undo", {token: undo}); await refresh(); toast(["Undone."]); } catch (e) { toast([e.message]); }
      });
      t.append(b);
    }
    t.hidden = false;
    clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true; }, 9000);
  }

  function render() {
    const skip = load(sessionStorage, SKIP), later = load(localStorage, LATER);
    const open = data.items.filter((i) => !skip.has(i.key) && !later.has(i.key));
    const parked = data.items.filter((i) => later.has(i.key));
    const skipped = data.items.filter((i) => skip.has(i.key) && !later.has(i.key)).length;
    let head = `${open.length} item${open.length === 1 ? "" : "s"} · ${data.uncategorised_eur} uncategorised (${data.share}% of spending)`;
    if (skipped) head += ` · ${skipped} skipped`;
    $("counter").textContent = head;
    $("queue").replaceChildren(...open.map((i, n) => row(i, n === 0, false)));
    $("empty").hidden = open.length > 0;
    $("laterbox").hidden = parked.length === 0;
    $("later").replaceChildren(...parked.map((i) => row(i, false, true)));
    current = open[0] || null;
    const pairs = (data.pairs || []).filter((p) => !skip.has(p.key));
    $("pairbox").hidden = pairs.length === 0;
    $("pairs").replaceChildren(...pairs.map(pairRow));
  }

  const CHECK = {
    differ: ["warn", "A bank line names an account number that is not in your .env. If that account is yours, add its number to .env: that settles this pair and every later one."],
    none: ["", "The bank lines carry no account numbers. Check the dates, names and descriptions."],
  };

  function legRow(dir, leg) {                       // one side of the pair: your account, then what the bank wrote for the other side
    const row = el("div", "leg");
    row.append(el("span", "dir", dir === "out" ? "Out" : "In"));
    const who = el("span", "who");
    who.append(el("strong", "", leg.account));
    if (leg.own) who.append(el("span", "mono muted", ` ${leg.own}`));
    const line = el("span", "line muted small");
    const bits = [leg.date, leg.numbered ? `${dir === "out" ? "to" : "from"} an account not in .env` : "no account number on the line"];
    if (leg.name) bits.push(leg.name);
    line.textContent = bits.join(" · ");
    if (leg.desc) line.append(el("span", "desc", leg.desc));
    row.append(who, line);
    return row;
  }

  function pairRow(p) {
    const li = el("li", "item pair");
    const body = el("div", "pairbody");
    const head = el("div", "itemhead");
    head.append(el("strong", "", `${p.amount} from ${p.from_account} to ${p.to_account}`), el("span", "muted small", p.date));
    body.append(head);
    if (p.out && p.in) {
      body.append(legRow("out", p.out), legRow("in", p.in));
      const [cls, text] = CHECK[p.check] || CHECK.none;
      body.append(el("p", `check small ${cls}`, text));
    }
    li.append(body);
    const acts = el("div", "acts");
    const ok = el("button", "btn small-btn", "Confirm transfer"); ok.type = "button";
    ok.addEventListener("click", () => transfer(p.txn_ids));
    const no = el("button", "link", "not a transfer"); no.type = "button";
    no.addEventListener("click", () => park(p, sessionStorage, SKIP));
    acts.append(ok, no);
    li.append(acts);
    return li;
  }

  async function transfer(ids) {
    if (busy) return;
    busy = true;
    try { const out = await post("/inbox/transfer", {txn_ids: ids}); await refresh(); toast(out.lines, out.undo); }
    catch (e) { toast([e.message]); }
    finally { busy = false; }
  }

  function row(i, active, parked) {
    const li = el("li", active ? "item active" : "item");
    const top = el("div", "itemhead");
    top.append(el("strong", "", i.merchant), el("span", "num " + (i.total.startsWith("-") ? "neg" : ""), i.total));
    const meta = el("div", "muted small",
      `${KINDS[i.kind] || i.kind} · ${i.count} transaction${i.count === 1 ? "" : "s"} · ${i.first === i.last ? i.first : i.first + " to " + i.last}`);
    const sample = el("div", "muted small", i.sample);
    const sugg = el("div", "suggest");
    i.suggestions.forEach((c, n) => {
      const b = el("button", "btn small-btn"); b.type = "button";
      b.append(el("span", "k", String(n + 1)), el("span", `dot g-${(data.groups || {})[c] || "admin"}`), document.createTextNode(c));
      b.addEventListener("click", () => accept(i, c));
      sugg.append(b);
    });
    const other = el("select", "small"); other.setAttribute("aria-label", "Other category");
    other.append(el("option", "", "Other category…"), ...Object.keys(data.categories).map((c) => { const o = el("option", "", c); o.value = c; return o; }));
    other.addEventListener("change", () => { if (other.selectedIndex > 0) accept(i, other.value); });
    const acts = el("div", "acts");
    const mk = (label, fn) => {                       // "r rule…" -> a key cap for "r", then the words
      const b = el("button", "link"); b.type = "button"; b.addEventListener("click", fn);
      const m = /^([a-z]) (.*)$/.exec(label);
      if (m) b.append(el("kbd", "", m[1]), document.createTextNode(m[2])); else b.textContent = label;
      return b;
    };
    acts.append(other, mk("r rule…", () => openRule(i)));
    if (i.kind === "ambiguous-transfer") acts.append(mk("t my own account", () => transfer(i.txn_ids)));
    if (parked) acts.append(mk("back to queue", () => { const s = load(localStorage, LATER); s.delete(i.key); save(localStorage, LATER, s); render(); }));
    else acts.append(mk("n skip", () => park(i, sessionStorage, SKIP)), mk("l later", () => park(i, localStorage, LATER)));
    li.append(top, meta, sample, sugg, acts);
    return li;
  }

  function park(i, store, key) { const s = load(store, key); s.add(i.key); save(store, key, s); render(); }

  let busy = false;                                   // one change at a time: a repeated key press must not re-apply a stale item
  async function accept(i, category) {
    if (busy) return;
    busy = true;
    try { await acceptNow(i, category); } finally { busy = false; }
  }
  async function acceptNow(i, category) {
    const body = i.has_name ? {scope: "merchant", category, txn_ids: [i.example_id], text: "", new_kind: "spending"}
                            : {scope: "this", category, txn_ids: i.txn_ids, text: "", new_kind: "spending"};
    try { const out = await post("/corrections/apply", body); await refresh(); toast(out.lines, out.undo); }
    catch (e) { toast([e.message]); }
  }

  let ruleItem = null, ruleTimer = null;
  function openRule(i) {
    ruleItem = i;
    $("rulewhat").textContent = `${i.merchant}: ${i.count} transaction${i.count === 1 ? "" : "s"}`;
    $("ruletext").value = i.merchant;
    $("rulecat").replaceChildren(...[...i.suggestions, ...Object.keys(data.categories).filter((c) => !i.suggestions.includes(c))]
      .map((c) => { const o = el("option", "", c); o.value = c; return o; }));
    $("rule").showModal();
    previewRule();
  }
  const ruleBody = () => ({scope: "contains", category: $("rulecat").value, txn_ids: [ruleItem.example_id], text: $("ruletext").value, new_kind: "spending"});
  async function previewRule() {
    $("ruleerr").textContent = ""; $("rulepreview").replaceChildren();
    if ($("ruletext").value.trim().length < 3) { $("ruleapply").disabled = true; return; }
    try {
      const out = await post("/corrections/preview", ruleBody());
      $("ruleapply").disabled = out.count === 0;
      $("rulepreview").append(el("strong", "", out.count === 0 ? "Nothing would change." : `Will change ${out.count} transaction${out.count === 1 ? "" : "s"}:`),
        el("ul", ""));
      for (const r of out.rows) $("rulepreview").lastChild.append(el("li", "", `${r.date}  ${r.merchant}: ${r.from} → ${r.to}`));
    } catch (e) { $("ruleapply").disabled = true; $("ruleerr").textContent = e.message; }
  }
  $("ruletext").addEventListener("input", () => { clearTimeout(ruleTimer); ruleTimer = setTimeout(previewRule, 200); });
  $("rulecat").addEventListener("change", previewRule);
  $("ruleapply").addEventListener("click", async () => {
    try { const out = await post("/corrections/apply", ruleBody()); $("rule").close(); await refresh(); toast(out.lines, out.undo); }
    catch (e) { $("ruleerr").textContent = e.message; }
  });

  document.addEventListener("keydown", (ev) => {
    if (!current || ev.ctrlKey || ev.metaKey || ev.altKey || $("rule").open) return;
    if (["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
    if (/^[1-9]$/.test(ev.key)) { const c = current.suggestions[Number(ev.key) - 1]; if (c) { ev.preventDefault(); accept(current, c); } }
    else if (ev.key === "n") park(current, sessionStorage, SKIP);
    else if (ev.key === "l") park(current, localStorage, LATER);
    else if (ev.key === "r") { ev.preventDefault(); openRule(current); }
    else if (ev.key === "t" && current.kind === "ambiguous-transfer") transfer(current.txn_ids);
  });

  async function refresh() {
    const res = await fetch("/inbox/items");
    data = await res.json();
    data.pairs = data.pairs || [];
    for (const i of [...data.items, ...data.pairs]) i.key = await hash(i.key);
    const live = new Set([...data.items, ...data.pairs].map((i) => i.key));
    for (const [store, k] of [[sessionStorage, SKIP], [localStorage, LATER]]) save(store, k, new Set([...load(store, k)].filter((h) => live.has(h))));
    render();
  }
  refresh().catch(() => { $("counter").textContent = "could not load the queue"; });
})();
