// Progressive enhancement: every offer is already in the HTML. This script only
// toggles the theme and palette, and filters, sorts and compares offer cards.
const root = document.documentElement;

function store(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    // Storage unavailable: the choice lasts for this page only.
  }
}

// Theme and palette
const themeButton = document.getElementById("theme");
function showTheme() {
  themeButton?.setAttribute("aria-pressed", String(root.dataset.theme === "dark"));
}
showTheme();
themeButton?.addEventListener("click", () => {
  root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
  store("bank-flux-theme", root.dataset.theme);
  showTheme();
});
for (const input of document.querySelectorAll('input[name="palette"]')) {
  input.checked = input.value === root.dataset.palette;
  input.addEventListener("change", () => {
    root.dataset.palette = input.value;
    store("bank-flux-palette", input.value);
  });
}

// Close the countries menu on outside click or Escape.
const menu = document.querySelector("details.menu");
document.addEventListener("click", event => {
  if (menu?.open && !menu.contains(event.target)) menu.open = false;
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && menu?.open) {
    menu.open = false;
    menu.querySelector("summary").focus();
  }
});

// Offer lists
const list = document.querySelector(".offers");
const form = document.querySelector(".toolbar");
if (list && form) setUpList(list, form);

function setUpList(list, form) {
  form.hidden = false; // the toolbar only works with this script
  const cards = [...list.querySelectorAll(".offer")];
  const original = new Map(cards.map((card, index) => [card, index]));
  const count = form.querySelector("[data-count]");
  const empty = document.querySelector(".empty");
  const moreWrap = document.querySelector(".more-wrap");
  const toggle = form.querySelector(".filters-toggle");
  const panel = form.querySelector(".filter-panel");
  const activeCount = form.querySelector("[data-active-count]");
  const ranges = [...form.querySelectorAll("select[data-range]")];
  const selects = [form.elements.p, form.elements.src, ...ranges].filter(Boolean);
  const pageSize = 30;
  let limit = pageSize;

  // Restore state from the URL so filtered views can be shared.
  const params = new URLSearchParams(location.search);
  form.elements.q.value = params.get("q") ?? "";
  const pick = (select, value) => {
    if (select && [...select.options].some(option => option.value === value)) select.value = value;
  };
  pick(form.elements.sort, params.get("sort"));
  for (const select of selects) pick(select, params.get(select.name));
  const active = new Set((params.get("f") ?? "").split(",").filter(Boolean));
  for (const box of form.querySelectorAll('input[name="f"]')) box.checked = active.has(box.value);

  function number(card, key) {
    const value = card.dataset[camel(`s-${key}`)];
    return value === undefined ? null : Number(value);
  }

  function matches(card, query, filters, provider, source, bounds) {
    if (query && !card.dataset.search.includes(query)) return false;
    if (provider && card.dataset.provider !== provider) return false;
    if (source && card.dataset.kind !== source) return false;
    const cardTags = card.dataset.tags.split(" ");
    if (!filters.every(tag => cardTags.includes(tag))) return false;
    return bounds.every(([kind, key, bound]) => {
      const value = number(card, key);
      if (value === null) return false;
      return kind === "max" ? value <= bound : value >= bound;
    });
  }

  function apply({ resetPage = true } = {}) {
    if (resetPage) limit = pageSize;
    const query = form.elements.q.value.trim().toLowerCase();
    const filters = [...form.querySelectorAll('input[name="f"]:checked')].map(box => box.value);
    const provider = form.elements.p?.value ?? "";
    const source = form.elements.src?.value ?? "";
    const bounds = ranges.filter(select => select.value).map(select => [select.dataset.range, select.dataset.key, Number(select.value)]);

    const sort = form.elements.sort.value;
    const ascending = form.elements.sort.selectedOptions[0]?.dataset.asc === "1";
    const sorted = [...cards].sort((a, b) => {
      if (sort === "provider") return a.dataset.search.localeCompare(b.dataset.search);
      if (sort === "confirmed") return (b.dataset.confirmed || "").localeCompare(a.dataset.confirmed || "");
      const x = number(a, sort);
      const y = number(b, sort);
      if (x === null && y === null) return original.get(a) - original.get(b);
      if (x === null) return 1;
      if (y === null) return -1;
      return (ascending ? x - y : y - x)
        || Number(a.dataset.tie) - Number(b.dataset.tie)
        || original.get(a) - original.get(b);
    });
    list.append(...sorted);

    let matched = 0;
    for (const card of sorted) {
      const visible = matches(card, query, filters, provider, source, bounds);
      if (visible) matched += 1;
      card.hidden = !visible || matched > limit;
    }
    count.textContent = `${Math.min(matched, limit)}`;
    count.parentElement.lastChild.textContent = ` of ${matched}${matched === cards.length ? "" : ` matching (${cards.length} in total)`}`;
    if (empty) empty.hidden = matched > 0;
    if (moreWrap) {
      moreWrap.hidden = matched <= limit;
      moreWrap.querySelector("button").textContent = `Show ${Math.min(pageSize, matched - limit)} more`;
    }
    const activeFilters = filters.length + bounds.length + (provider ? 1 : 0) + (source ? 1 : 0);
    if (activeCount) activeCount.textContent = activeFilters ? `(${activeFilters})` : "";

    const next = new URLSearchParams();
    if (query) next.set("q", query);
    if (sort !== form.elements.sort.options[0].value) next.set("sort", sort);
    if (filters.length) next.set("f", filters.join(","));
    for (const select of selects) if (select.value) next.set(select.name, select.value);
    const search = next.toString();
    history.replaceState(null, "", search ? `?${search}${location.hash}` : location.pathname + location.hash);
  }

  form.addEventListener("input", () => apply());
  form.addEventListener("submit", event => event.preventDefault());
  for (const button of document.querySelectorAll("[data-reset]")) {
    button.addEventListener("click", () => {
      form.reset();
      apply();
    });
  }
  moreWrap?.querySelector("button").addEventListener("click", () => {
    limit += pageSize;
    apply({ resetPage: false });
  });
  // Table or cards (phones always get cards, see styles.css).
  const viewButtons = [...form.querySelectorAll("[data-view]")];
  function setView(view) {
    list.classList.toggle("as-table", view === "table");
    for (const button of viewButtons) button.setAttribute("aria-pressed", String(button.dataset.view === view));
  }
  let savedView = null;
  try {
    savedView = localStorage.getItem("bank-flux-view");
  } catch {
    // Storage unavailable: use the default.
  }
  setView(savedView === "cards" ? "cards" : "table");
  for (const button of viewButtons) {
    button.addEventListener("click", () => {
      setView(button.dataset.view);
      store("bank-flux-view", button.dataset.view);
    });
  }
  toggle?.addEventListener("click", () => {
    const open = toggle.getAttribute("aria-expanded") !== "true";
    toggle.setAttribute("aria-expanded", String(open));
    panel.classList.toggle("open", open);
  });
  apply();
  setUpCompare(list);
}

function camel(text) {
  return text.replace(/-([a-z0-9])/g, (_, letter) => letter.toUpperCase());
}

// Compare up to four offers side by side.
function setUpCompare(list) {
  const tray = document.querySelector(".tray");
  const dialog = document.querySelector(".compare-dialog");
  if (!tray || !dialog) return;
  const limit = 4;
  const boxes = [...list.querySelectorAll(".compare-toggle input")];
  const chosen = () => boxes.filter(box => box.checked);

  function refresh() {
    const picked = chosen();
    tray.hidden = picked.length === 0;
    tray.querySelector("[data-tray-count]").textContent = picked.length;
    tray.querySelector("[data-tray-open]").disabled = picked.length < 2;
    for (const box of boxes) box.disabled = !box.checked && picked.length >= limit;
  }

  list.addEventListener("change", event => {
    if (event.target.matches(".compare-toggle input")) refresh();
  });
  tray.querySelector("[data-tray-clear]").addEventListener("click", () => {
    for (const box of boxes) box.checked = false;
    refresh();
  });
  tray.querySelector("[data-tray-open]").addEventListener("click", () => {
    const cards = chosen().map(box => box.closest(".offer"));
    const table = dialog.querySelector(".compare-table");
    const labels = [];
    const values = cards.map(card => {
      const map = new Map();
      for (const row of card.querySelectorAll(".facts > div")) {
        const label = row.querySelector("dt").textContent;
        if (!labels.includes(label)) labels.push(label);
        map.set(label, row.querySelector("dd").textContent);
      }
      return map;
    });
    table.replaceChildren();
    const head = table.createTHead().insertRow();
    head.append(document.createElement("td"));
    for (const card of cards) {
      const th = document.createElement("th");
      th.scope = "col";
      const provider = document.createElement("span");
      provider.className = "provider";
      provider.textContent = card.querySelector(".provider").textContent;
      th.append(provider, document.createElement("br"), card.querySelector("h3").textContent);
      head.append(th);
    }
    const body = table.createTBody();
    const figureRow = body.insertRow();
    const figureHead = document.createElement("th");
    figureHead.scope = "row";
    figureHead.textContent = "Headline";
    figureRow.append(figureHead);
    for (const card of cards) figureRow.insertCell().textContent = card.querySelector(".figure").textContent.trim();
    for (const label of labels) {
      const row = body.insertRow();
      const th = document.createElement("th");
      th.scope = "row";
      th.textContent = label;
      row.append(th);
      for (const map of values) {
        const cell = row.insertCell();
        cell.textContent = map.get(label) ?? "–";
        if (!map.has(label)) cell.className = "none";
      }
    }
    const linkRow = body.insertRow();
    linkRow.append(document.createElement("th"));
    for (const card of cards) {
      const link = card.querySelector("a.go").cloneNode(true);
      linkRow.insertCell().append(link);
    }
    dialog.showModal();
  });
  dialog.querySelector("[data-dialog-close]").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", event => {
    if (event.target === dialog) dialog.close();
  });
  refresh();
}
