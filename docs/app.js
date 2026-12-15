const byId = id => document.getElementById(id);

const themeSwitch = byId("theme");
const systemTheme = matchMedia("(prefers-color-scheme: dark)");
let savedTheme;
try {
  savedTheme = localStorage.getItem("bank-flux-theme");
} catch {
  // The switch still works when browser storage is unavailable.
}
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  themeSwitch.setAttribute("aria-pressed", theme === "dark");
}
const preferredTheme = () => systemTheme.matches ? "dark" : "light";
applyTheme(savedTheme === "light" || savedTheme === "dark" ? savedTheme : preferredTheme());
systemTheme.addEventListener("change", () => {
  if (savedTheme !== "light" && savedTheme !== "dark") applyTheme(preferredTheme());
});
themeSwitch.addEventListener("click", () => {
  savedTheme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  applyTheme(savedTheme);
  try {
    localStorage.setItem("bank-flux-theme", savedTheme);
  } catch {
    // Keep the new setting for this page.
  }
});

const palettes = ["indigo", "ocean", "forest", "coral", "plum"];
function applyPalette(palette) {
  document.documentElement.dataset.palette = palette;
  for (const input of document.querySelectorAll('input[name="palette"]')) input.checked = input.value === palette;
}
let savedPalette;
try {
  savedPalette = localStorage.getItem("bank-flux-palette");
} catch {
  // Use the default palette when browser storage is unavailable.
}
// A ?palette= link previews a palette without changing the saved choice.
const linkedPalette = new URLSearchParams(location.search).get("palette");
applyPalette([linkedPalette, savedPalette].find(palette => palettes.includes(palette)) ?? "indigo");
byId("palette-menu").addEventListener("change", event => {
  applyPalette(event.target.value);
  try {
    localStorage.setItem("bank-flux-palette", event.target.value);
  } catch {
    // Keep the palette for this page.
  }
});

const categories = {
  checking: {
    heading: "Current accounts",
    description: "Compare account fees, card purchase fees and ATM access.",
    columns: [
      ["fee", "Monthly fee", "money"], ["fee_waiver", "Fee can be waived", "bool"],
      ["debit_cost", "Debit card"], ["eu_payment", "EUR purchases (EU/EEA)"],
      ["foreign_payment", "Foreign-currency purchases"], ["atm", "ATM withdrawals"],
    ],
    extra: [["monthly_deposit", "Monthly funding threshold", "money"], ["min_balance", "Balance threshold", "money"]],
    sorts: [["bank", "Provider A–Z"], ["fee", "Monthly fee"]],
  },
  cards: {
    heading: "Credit cards",
    description: "Compare credit, charge and debit cards by annual fee, foreign purchase fees and repayment terms.",
    columns: [
      ["card_type", "Card type", "type"], ["annual_fee", "Annual fee", "money"],
      ["eu_payment", "EUR purchases (EU/EEA)"], ["fx", "Foreign-currency purchases", "percent"], ["apr", "Purchase APR"], ["rewards", "Rewards"],
    ],
    extra: [["cash", "Cash withdrawal fees"], ["repayment", "Repayment options"]],
    sorts: [["annual_fee", "Lowest annual fee"], ["fx", "Lowest foreign purchase fee"], ["bank", "Provider A–Z"]],
  },
  savings: {
    heading: "Savings accounts",
    description: "Compare introductory and ongoing rates and estimate interest for your balance.",
    columns: [
      ["rate", "Headline rate", "percent"], ["ongoing", "Ongoing rate", "percent"],
      ["promo_months", "Intro period", "months"], ["estimate", "Est. interest", "money"],
      ["withdrawals", "Withdrawals"],
    ],
    extra: [["promo_cap", "Introductory balance cap", "cap"], ["min_interest_balance", "Minimum balance to earn interest", "money"], ["protection", "Deposit protection"]],
    sorts: [["estimate", "Highest estimated interest"], ["rate", "Highest headline rate"], ["bank", "Provider A–Z"]],
  },
};
const params = new URLSearchParams(location.search);
const snapshotMode = document.documentElement.dataset.mode === "snapshot";
let snapshot;
let category = Object.hasOwn(categories, params.get("category")) ? params.get("category") : "checking";
let markets;
let offers = [];
let requestVersion = 0;
let loading = true;
let error = "";
const market = byId("market");
const sort = byId("sort");
const dialog = byId("dialog");

function element(tag, value, className) {
  const node = document.createElement(tag);
  if (value != null) node.textContent = value;
  if (className) node.className = className;
  return node;
}

async function getJSON(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error("The comparison service could not load this data.");
  return response.json();
}

function currency(value, digits = 0) {
  return new Intl.NumberFormat("en", {
    style: "currency", currency: markets[market.value].currency,
    minimumFractionDigits: digits, maximumFractionDigits: Math.max(digits, 2),
  }).format(value);
}

function format(value, kind, field) {
  if (value == null) return "—";
  if (kind === "money") return currency(value, value === 0 ? 0 : 2);
  if (kind === "cap") return value === 0 ? "No stated limit" : currency(value);
  if (kind === "percent") return `${value}%`;
  if (kind === "months") return value ? `${value} mo.` : "Standard rate";
  if (kind === "type") return value[0].toUpperCase() + value.slice(1);
  if (kind === "bool") return value ? "Yes" : "No";
  return value;
}

function estimatedInterest(terms) {
  const balanceInput = byId("balance");
  const balance = balanceInput.valueAsNumber;
  const months = Number(byId("period").value);
  if (!balanceInput.validity.valid || !Number.isFinite(balance) || terms.rate == null || terms.promo_months == null) return null;
  if (terms.min_interest_balance != null && balance < terms.min_interest_balance) return 0;
  if (terms.promo_months === 0) {
    const rateBalance = Math.min(balance, terms.standard_rate_cap ?? balance);
    const excess = balance - rateBalance;
    if (excess > 0 && terms.above_cap_rate == null) return null;
    return (rateBalance * terms.rate + excess * (terms.above_cap_rate ?? 0)) * months / 1200;
  }
  if (terms.promo_cap == null) return null;
  const promoMonths = Math.min(terms.promo_months, months);
  const promoBalance = terms.promo_cap === 0 ? balance : Math.min(balance, terms.promo_cap);
  const standardBalanceMonths = balance * months - promoBalance * promoMonths;
  if (standardBalanceMonths > 0 && terms.ongoing == null) return null;
  return (promoBalance * promoMonths * terms.rate + standardBalanceMonths * (terms.ongoing ?? 0)) / 1200;
}

function openDialog(title, content) {
  byId("dialog-title").textContent = title;
  byId("dialog-content").replaceChildren(...content);
  dialog.showModal();
}

const methodology = () => openDialog("Methodology", [
  element("p", "Current accounts show the standard monthly fee before any waiver. Use the fee filter to find accounts with no monthly fee, a waivable fee, or a fixed fee. See offer details for qualifying balance, funding and eligibility rules."),
  element("p", "Cards are grouped by credit, charge or debit. Purchase APR and cash withdrawal terms can differ. Select Details to see the available terms."),
  element("p", "Purchase columns show card issuer fees. Euro-area markets show fees for euro purchases in the EU/EEA. The other markets show fees for domestic purchases in their local currency. Foreign-currency fees apply when the purchase currency differs from the account or card billing currency. ATM charges are shown separately."),
  element("p", "Savings estimates use simple interest before tax, with a constant balance and unchanged rates. The introductory rate applies up to its duration and cap. Any remaining balance and time use the ongoing rate. A dash indicates missing information."),
  element("p", "The update service checks configured provider documents. Offers stay listed with their last confirmation date until a successful check shows the product was withdrawn or its terms changed. A source that is temporarily unreachable does not remove an offer."),
]);
document.querySelectorAll("[data-method]").forEach(button => button.addEventListener("click", methodology));

function sourceLink(url, label) {
  const link = element("a", label);
  link.href = url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

function marketPayment(currency = "EUR") {
  return currency === "EUR"
    ? {field: "eu_payment", label: "EUR (EU/EEA)", heading: "EUR purchases (EU/EEA)"}
    : {field: "local_payment", label: currency, heading: `Domestic purchases (${currency})`};
}

function comparisonColumns(config) {
  const payment = marketPayment(markets?.[market.value]?.currency);
  return config.columns.map(column => column[0] === "eu_payment" ? [payment.field, payment.heading] : column);
}

function showOffer(offer, estimate) {
  const config = categories[category];
  const content = [element("p", offer.name)];
  if (offer.verified_at) {
    const date = new Intl.DateTimeFormat("en", {dateStyle: "medium", timeZone: "UTC"}).format(new Date(offer.verified_at));
    content.push(element("p", offer.verification_source === "comparison" ? `Last confirmed on a comparison site ${date}` : `Last verified ${date}`));
    const links = element("div", null, "offer-links");
    if (offer.bank_website) links.append(sourceLink(offer.bank_website, "Visit bank website"));
    links.append(sourceLink(offer.url, offer.verification_source === "comparison" ? "Comparison source" : "Provider terms"));
    content.push(links);
    if (offer.note) content.push(element("p", offer.note));
    if (offer.references?.length) {
      const references = element("ul");
      for (const {url, label} of offer.references) {
        const item = element("li");
        item.append(sourceLink(url, label));
        references.append(item);
      }
      content.push(references);
    }

  }
  const terms = element("dl");
  for (const [field, label, kind] of [...comparisonColumns(config), ...config.extra]) {
    terms.append(element("dt", label), element("dd", format(field === "estimate" ? estimate : offer.terms[field], kind, field)));
  }
  content.push(terms);
  if (offer.evidence) {
    const details = element("details");
    const evidence = element("dl");
    for (const [field, label] of [...comparisonColumns(config), ...config.extra]) {
      if (offer.evidence[field]) {
        const description = element("dd", offer.evidence[field]);
        const url = offer.evidence_urls?.[field];
        if (url) description.append(document.createTextNode(" "), sourceLink(url, "Source"));
        evidence.append(element("dt", label), description);
      }
    }
    details.append(element("summary", "Source excerpts"), evidence);
    content.push(details);
  }
  openDialog(offer.bank, content);
}

function providerCell(offer) {
  const cell = element("td");
  const row = element("div", null, "provider");
  const initial = element("span", offer.bank.trim().slice(0, 2).toUpperCase(), "provider-mark");
  initial.setAttribute("aria-hidden", "true");
  const label = element("div");
  label.append(element("strong", offer.bank), element("small", offer.name));
  if (offer.verification_source === "comparison") label.append(element("span", "Comparison site", "source-badge"));
  if (offer.bank_logo) {
    const logo = element("img", null, "provider-logo");
    logo.alt = "";
    logo.width = 34;
    logo.height = 34;
    logo.loading = "lazy";
    logo.addEventListener("error", () => logo.replaceWith(initial), {once: true});
    logo.src = offer.bank_logo;
    row.append(logo);
  } else {
    row.append(initial);
  }
  row.append(label);
  cell.append(row);
  return cell;
}

function accountFeeType(terms) {
  if (terms.fee_waiver === true) return "waivable";
  if (terms.fee_waiver !== false || terms.fee == null) return "";
  return terms.fee === 0 ? "free" : "paid";
}

function selectedFilters(name) {
  return [...document.querySelectorAll(`input[name="${name}"]:checked`)].map(input => input.value);
}

function hasNoPurchaseFee(value) {
  return value === 0 || (typeof value === "string" && /^0%(?: \((?:Visa debit|Welcome debit)\))?$/.test(value));
}

function renderRows() {
  const config = categories[category];
  const search = byId("search").value.trim().toLocaleLowerCase();
  const cardTypes = category === "cards" ? selectedFilters("card-type") : [];
  const accountFees = category === "checking" ? selectedFilters("account-fee") : [];
  const payment = marketPayment(markets?.[market.value]?.currency);
  const noAnnualFee = category === "cards" && byId("no-annual-fee").checked;
  const noMarketFee = category !== "savings" && byId("no-market-fee").checked;
  const noForeignFee = category !== "savings" && byId("no-fx-fee").checked;
  const matching = offers.filter(({bank, name, terms}) => `${bank} ${name}`.toLocaleLowerCase().includes(search)
    && (!cardTypes.length || cardTypes.includes(terms.card_type))
    && (!accountFees.length || accountFees.includes(accountFeeType(terms)))
    && (!noAnnualFee || terms.annual_fee === 0)
    && (!noMarketFee || hasNoPurchaseFee(terms[payment.field]))
    && (!noForeignFee || hasNoPurchaseFee(category === "cards" ? terms.fx : terms.foreign_payment)));
  const rows = matching.map(offer => ({
    offer,
    estimate: category === "savings" ? estimatedInterest(offer.terms) : null,
  }));
  const key = sort.value;
  rows.sort((a, b) => {
    const byBank = a.offer.bank.localeCompare(b.offer.bank);
    if (key === "bank") return byBank;
    const left = key === "estimate" ? a.estimate : a.offer.terms[key];
    const right = key === "estimate" ? b.estimate : b.offer.terms[key];
    if (left == null || right == null) return Number(left == null) - Number(right == null) || byBank;
    return (key === "estimate" || key === "rate" ? right - left : left - right) || byBank;
  });
  const headers = element("tr");
  const numeric = new Set(["money", "percent", "months"]);
  const columns = comparisonColumns(config);
  for (const [index, label] of ["Provider", ...columns.map(([, title]) => title), "Details"].entries()) {
    const kind = columns[index - 1]?.[2];
    const header = element("th", label, numeric.has(kind) ? "num" : index > columns.length ? "action" : null);
    header.scope = "col";
    headers.append(header);
  }
  byId("columns").replaceChildren(headers);
  byId("rows").replaceChildren(...rows.map(({offer, estimate}) => {
    const row = element("tr");
    row.append(providerCell(offer));
    for (const [field, title, kind] of columns) {
      const value = field === "estimate" ? estimate : offer.terms[field];
      const label = format(value, kind, field);
      const cell = element("td", null, numeric.has(kind) ? "num" : null);
      cell.dataset.label = title;
      if ((field === "fee" || field === "annual_fee") && value === 0) {
        cell.append(element("span", label, "good"));
      } else if (value == null) {
        const none = element("span", label, "none");
        none.title = "Not stated by the source";
        cell.append(none);
      } else {
        cell.textContent = label;
      }
      row.append(cell);
    }
    const cell = element("td", null, "action");
    const button = element("button", "Details", "details-button");
    button.type = "button";
    button.setAttribute("aria-label", `View details for ${offer.bank} ${offer.name}`);
    button.addEventListener("click", () => showOffer(offer, estimate));
    cell.append(button);
    row.append(cell);
    return row;
  }));
  byId("table-scroll").hidden = !rows.length;
  const empty = byId("empty");
  empty.hidden = !!rows.length;
  empty.textContent = loading ? "Loading offers…" : error || (offers.length
    ? "No offers match your filters."
    : "No current offers are available for this market and category.");
  byId("count").textContent = loading ? "Loading…" : error ? "Offers unavailable" : `${rows.length} ${rows.length === 1 ? "offer" : "offers"}`;
  const note = category === "savings" ? "Estimated interest before tax" : "All fees in local currency";
  byId("table-note").textContent = rows.length ? note : "";
  renderHighlights();
}

function best(field, pick) {
  return offers.reduce((top, offer) => {
    const value = offer.terms[field];
    return typeof value === "number" && pick(value) && (!top || value > top.terms[field]) ? offer : top;
  }, null);
}

function lowest(field) {
  return offers.reduce((low, offer) => {
    const value = offer.terms[field];
    return typeof value === "number" && value > 0 && (!low || value < low.terms[field]) ? offer : low;
  }, null);
}

// Three quick facts about this market and category; most double as one-click filters.
function renderHighlights() {
  const total = offers.length;
  const count = test => offers.filter(({terms}) => test(terms)).length;
  const cards = [{label: "Offers compared", value: loading ? "…" : String(total), note: markets?.[market.value]?.name ?? ""}];
  if (category === "checking") {
    cards.push({label: "No monthly fee", value: String(count(terms => terms.fee === 0)), note: `of ${total} accounts`,
      control: 'input[name="account-fee"][value="free"]'});
    const cheapest = lowest("fee");
    cards.push({label: "Lowest paid fee", value: cheapest ? format(cheapest.terms.fee, "money") : "—", note: cheapest ? `${cheapest.bank} · per month` : "No paid accounts listed"});
  } else if (category === "cards") {
    cards.push({label: "No annual fee", value: String(count(terms => terms.annual_fee === 0)), note: `of ${total} cards`, control: "#no-annual-fee"});
    cards.push({label: "No foreign-currency fee", value: String(count(terms => hasNoPurchaseFee(terms.fx))), note: `of ${total} cards`, control: "#no-fx-fee"});
  } else {
    const top = best("rate", () => true);
    cards.push({label: "Best headline rate", value: top ? format(top.terms.rate, "percent") : "—", note: top ? top.bank : "No rates listed", sort: "rate"});
    const ongoing = best("ongoing", () => true);
    cards.push({label: "Best ongoing rate", value: ongoing ? format(ongoing.terms.ongoing, "percent") : "—", note: ongoing ? `${ongoing.bank} · after any intro` : "No rates listed"});
  }
  byId("highlights").replaceChildren(...cards.map(({label, value, note, control, sort: sortKey}) => {
    const actionable = Boolean(control || sortKey) && !loading && total > 0;
    const card = element(actionable ? "button" : "div", null, "highlight");
    if (actionable) {
      card.type = "button";
      card.dataset.action = control ? "filter" : "sort";
      const input = control && document.querySelector(control);
      const active = input ? input.checked : sort.value === sortKey;
      card.setAttribute("aria-pressed", active);
      card.title = input ? (active ? "Remove this filter" : "Show only these offers") : "Sort by this";
      card.addEventListener("click", () => {
        if (input) input.checked = !input.checked;
        else sort.value = sortKey;
        renderRows();
      });
    }
    card.append(element("span", label, "highlight-label"), element("strong", loading ? "…" : value, "highlight-value"),
      element("span", loading ? "" : note, "highlight-note"));
    return card;
  }));
}

function showLatestVerification() {
  const latest = offers.reduce((date, offer) => {
    const verified = offer.verified_at;
    return verified && (!date || Date.parse(verified) > Date.parse(date)) ? verified : date;
  }, null);
  const label = byId("latest-verification");
  label.hidden = !latest;
  if (latest) {
    const stamp = byId("latest-verification-date");
    stamp.dateTime = latest;
    stamp.textContent = new Intl.DateTimeFormat("en", {dateStyle: "medium", timeZone: "UTC"}).format(new Date(latest));
  }
}

let refreshPoll;

async function update() {
  const currentRequest = ++requestVersion;
  const config = categories[category];
  const country = markets[market.value];
  byId("comparison-title").textContent = config.heading;
  byId("comparison-description").textContent = config.description;
  byId("currency").textContent = country.currency;
  byId("market-fee-label").textContent = `No fee in ${marketPayment(country.currency).label}`;
  byId("country-name").textContent = country.name;
  byId("market-flag").textContent = country.flag;
  byId("country-flag").textContent = country.flag;
  byId("purchase-filters").hidden = category === "savings";
  byId("fee-control").hidden = category !== "checking";
  byId("type-control").hidden = category !== "cards";
  byId("annual-fee-control").hidden = category !== "cards";
  byId("savings-controls").hidden = category !== "savings";
  byId("balance-label").textContent = `Balance (${country.currency})`;
  document.querySelectorAll(".tab").forEach(tab => tab.setAttribute("aria-pressed", tab.dataset.category === category));
  if (sort.dataset.category !== category) {
    sort.replaceChildren(...config.sorts.map(([value, label]) => new Option(label, value)));
    sort.dataset.category = category;
  }
  const query = new URLSearchParams({country: market.value, category});
  history.replaceState(null, "", `?${query}`);
  loading = true;
  error = "";
  offers = [];
  showLatestVerification();
  renderRows();
  try {
    if (snapshotMode) {
      offers = snapshot.offers[market.value][category];
    } else {
      const data = await getJSON(`/api/offers?${query}`);
      if (currentRequest !== requestVersion) return;
      offers = data.offers;
    }
  } catch (exception) {
    if (currentRequest !== requestVersion) return;
    error = exception.message;
  }
  loading = false;
  showLatestVerification();
  renderRows();
}

async function refreshSources(mode) {
  clearTimeout(refreshPoll);
  const status = byId("refresh-status");
  const buttons = document.querySelectorAll("[data-refresh]");
  if (mode) {
    status.textContent = `Requesting a ${mode} refresh…`;
    buttons.forEach(button => { button.disabled = true; });
  }
  try {
    const response = await fetch(mode ? `/api/refresh?mode=${mode}` : "/api/refresh", mode
      ? {method: "POST", headers: {"X-Bank-Flux": "refresh"}} : {});
    if (!response.ok) throw new Error("Source check request failed.");
    const data = await response.json();
    buttons.forEach(button => { button.disabled = Boolean(data.requested_at && !data.completed_at); });
    if (!data.requested_at) return;
    if (!data.completed_at) {
      const progress = data.result ? JSON.parse(data.result) : null;
      status.textContent = progress?.phase === "comparison"
        ? `Reading comparison pages: ${progress.processed ?? 0} of ${progress.total ?? Object.keys(markets).length} markets checked.`
        : progress ? `Checking official documents: ${progress.processed} of ${progress.total} documents processed.`
        : "Update queued for all markets. The updater looks for products and provider terms first.";
      refreshPoll = setTimeout(() => refreshSources(false), 10000);
      return;
    }
    const results = JSON.parse(data.result);
    if (results.phase === "comparison") status.textContent = results.mode === "deep" ? "Deep refresh finished." : "Quick refresh finished.";
    else if (results.unconfirmed) status.textContent = "Source check finished. Offers with unconfirmed terms are hidden.";
    else if (results.verified || results.reused) status.textContent = "Source check finished. Verified offers are up to date.";
    else status.textContent = "Source check finished. No new confirmations were available.";
    if (results.comparison_offers) status.textContent += ` Found ${results.comparison_offers} offers on comparison pages.`;
    if (results.reused) status.textContent += ` Reused ${results.reused} recent checks.`;
    if (results.ai_unavailable) status.textContent += " AI was unavailable. Readable comparison tables were still checked.";
    if (results.snapshot_exported === false) status.textContent += " The static snapshot could not be generated.";
    update();
  } catch {
    buttons.forEach(button => { button.disabled = false; });
    status.textContent = "Could not load the source check status.";
  }
}

try {
  if (snapshotMode) {
    snapshot = await getJSON(new URL("./offers.json", import.meta.url));
    markets = snapshot.markets;
    const exported = new Intl.DateTimeFormat("en", {dateStyle: "medium", timeZone: "UTC"})
      .format(new Date(snapshot.exported_at));
    byId("refresh-status").textContent = `Published snapshot generated ${exported}. Open an offer for its verification date.`;
  } else {
    markets = await getJSON("/api/markets");
    document.querySelectorAll("[data-refresh]").forEach(button => {
      button.addEventListener("click", () => refreshSources(button.dataset.refresh));
    });
    refreshSources(false);
  }
  const sortedMarkets = Object.entries(markets).sort(([, first], [, second]) =>
    first.name.localeCompare(second.name, "en"));
  market.replaceChildren(...sortedMarkets.map(([code, country]) => new Option(country.name, code)));
  market.value = Object.hasOwn(markets, params.get("country")) ? params.get("country") : "DE";
  market.addEventListener("change", () => update());
  document.querySelectorAll(".tab").forEach(tab => tab.addEventListener("click", () => {
    category = tab.dataset.category;
    update();
  }));
  for (const id of ["search", "sort", "balance", "period"]) {
    byId(id).addEventListener("input", renderRows);
  }
  byId("purchase-filters").addEventListener("change", renderRows);
  update();
} catch (exception) {
  error = exception.message;
  loading = false;
  renderRows();
}
