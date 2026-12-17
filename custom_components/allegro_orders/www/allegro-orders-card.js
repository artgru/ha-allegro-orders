/*
 * Allegro – zamówienia: karta Lovelace (custom:allegro-orders-card)
 * Dostarczana przez integrację allegro_orders – nie trzeba dodawać zasobu ręcznie.
 */

const STATUS = {
  NEW: { icon: "mdi:star", color: "#f5a623" },
  PROCESSING: { icon: "mdi:cog", color: "#3d8bfd" },
  READY_FOR_SHIPMENT: { icon: "mdi:package-variant-closed", color: "#9b6cff" },
  READY_FOR_PICKUP: { icon: "mdi:storefront-outline", color: "#9b6cff" },
  SENT: { icon: "mdi:truck-delivery", color: "#2fb96b" },
  PICKED_UP: { icon: "mdi:check-circle", color: "#2fb96b" },
  CANCELLED: { icon: "mdi:close-circle", color: "#e5484d" },
  SUSPENDED: { icon: "mdi:pause-circle", color: "#8f8f8f" },
  RETURNED: { icon: "mdi:undo-variant", color: "#8f8f8f" },
};

const TRACK_ICON = {
  PENDING: "mdi:package-variant-closed-check",
  IN_TRANSIT: "mdi:truck-fast",
  RELEASED_FOR_DELIVERY: "mdi:truck-delivery-outline",
  OUT_FOR_DELIVERY: "mdi:truck-delivery-outline",
  AVAILABLE_FOR_PICKUP: "mdi:mailbox-up",
  NOTICE_LEFT: "mdi:note-alert-outline",
  DELIVERED: "mdi:home-check",
  RETURNED: "mdi:keyboard-return",
  ISSUE: "mdi:alert",
};

// Kurier z nazwy metody dostawy – pierwszy pasujący (np. „Allegro One Box, DPD” → DPD)
const CARRIERS = [
  ["InPost", /inpost|paczkomat/i],
  ["DPD", /\bdpd\b/i],
  ["DHL", /\bdhl\b/i],
  ["GLS", /\bgls\b/i],
  ["UPS", /\bups\b/i],
  ["FedEx", /fedex/i],
  ["ORLEN Paczka", /orlen/i],
  ["Poczta Polska", /poczta|pocztex/i],
  ["One Kurier", /one kurier/i],
  ["Allegro One", /allegro one/i],
];

const carrierOf = (o, mode) => {
  const ship = String(o.shipping || "—");
  if (mode === "shipping") return ship.replace(/^Allegro\s+/i, "");
  const hit = CARRIERS.find(([, re]) => re.test(ship));
  return hit ? hit[0] : ship.replace(/^Allegro\s+/i, "");
};

const DEFAULTS = {
  entity: "sensor.allegro_zamowienia",
  title: "Zamówienia Allegro",
  show_numbers: true,
  show_images: true,
  image_size: 56,
  show_price: true,
  show_message: true,
  show_buyer: false,
  show_tracking: true,
  show_status_select: true,
  show_filter: true,
  filter_by: "carrier",
  font_size: 14,
  background: "tint",
  product_click: "order",
  order_url: "https://allegro.pl/moje-allegro/sprzedaz/zamowienia/{order_id}",
  empty_text: "Brak zamówień do wysłania 🎉",
};

const esc = (v) =>
  String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const money = (v, cur) =>
  v == null ? "" : `${Number(v).toFixed(2).replace(".", ",")} ${cur === "PLN" || !cur ? "zł" : cur}`;

class AllegroOrdersCard extends HTMLElement {
  static getConfigForm() {
    return {
      schema: [
        { name: "entity", required: true, selector: { entity: { domain: "sensor", integration: "allegro_orders" } } },
        { name: "title", selector: { text: {} } },
        {
          type: "grid",
          name: "",
          schema: [
            { name: "show_numbers", selector: { boolean: {} } },
            { name: "show_images", selector: { boolean: {} } },
            { name: "show_price", selector: { boolean: {} } },
            { name: "show_message", selector: { boolean: {} } },
            { name: "show_buyer", selector: { boolean: {} } },
            { name: "show_tracking", selector: { boolean: {} } },
            { name: "show_status_select", selector: { boolean: {} } },
            { name: "show_filter", selector: { boolean: {} } },
          ],
        },
        {
          type: "grid",
          name: "",
          schema: [
            { name: "font_size", selector: { number: { min: 10, max: 24, step: 1, mode: "box", unit_of_measurement: "px" } } },
            { name: "image_size", selector: { number: { min: 24, max: 128, step: 4, mode: "box", unit_of_measurement: "px" } } },
          ],
        },
        {
          name: "filter_by",
          selector: {
            select: {
              mode: "dropdown",
              options: [
                { value: "carrier", label: "Kurier (InPost, DPD, DHL…)" },
                { value: "shipping", label: "Pełna metoda dostawy" },
              ],
            },
          },
        },
        {
          name: "background",
          selector: {
            select: {
              mode: "dropdown",
              custom_value: true,
              options: [
                { value: "tint", label: "Delikatny kolor statusu" },
                { value: "card", label: "Jak tło karty (z ramką)" },
                { value: "theme", label: "Z motywu (tło drugiego planu)" },
                { value: "none", label: "Przezroczyste" },
              ],
            },
          },
        },
        {
          name: "product_click",
          selector: {
            select: {
              mode: "dropdown",
              options: [
                { value: "order", label: "Otwórz zamówienie" },
                { value: "offer", label: "Otwórz ofertę na Allegro" },
                { value: "none", label: "Nic nie rób" },
              ],
            },
          },
        },
        { name: "order_url", selector: { text: {} } },
      ],
      computeLabel: (s) =>
        ({
          entity: "Encja",
          title: "Tytuł",
          show_numbers: "Numeracja (Lp)",
          show_images: "Zdjęcia",
          show_price: "Kwoty",
          show_message: "Komentarz kupującego",
          show_buyer: "Login kupującego",
          show_tracking: "Status przesyłki",
          show_status_select: "Zmiana statusu z karty",
          show_filter: "Filtr kurierów",
          filter_by: "Filtruj według",
          font_size: "Wielkość czcionki",
          background: "Tło zamówień (albo własny kolor CSS)",
          image_size: "Wielkość zdjęć",
          product_click: "Kliknięcie w produkt",
          order_url: "Adres zamówienia ({order_id})",
        })[s.name] ?? s.name,
    };
  }

  static getStubConfig() {
    // pełne wartości domyślne – edytor wizualny pokazuje wtedy prawdziwy stan przełączników
    const { empty_text, ...rest } = DEFAULTS;
    return { ...rest };
  }

  setConfig(config) {
    this._config = { ...DEFAULTS, ...(config || {}) };
    this._lastState = undefined;
    try {
      this._filter = localStorage.getItem(this._storeKey()) || null;
    } catch (e) {
      this._filter = null;
    }
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    const st = hass.states[this._config?.entity];
    // przerysuj tylko gdy zmienił się stan sensora (nie przy każdej zmianie w HA)
    if (st !== this._lastState) {
      this._lastState = st;
      this._render();
    }
  }

  getCardSize() {
    const n = (this._lastState?.attributes?.order_groups || []).length;
    return 1 + n * 2;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6 };
  }

  _link(o, item) {
    const c = this._config;
    if (c.product_click === "offer" && item.offer_id) return `https://allegro.pl/oferta/${encodeURIComponent(item.offer_id)}`;
    if (c.product_click === "order") return c.order_url.replace("{order_id}", encodeURIComponent(o.order_id));
    return null;
  }

  _storeKey() {
    return `allegro-orders-card:filter:${this._config?.entity}:${this._config?.title || ""}`;
  }

  _bg() {
    // tło bloku zamówienia; --c = kolor statusu danego zamówienia
    const b = String(this._config.background || "tint").trim();
    const map = {
      tint: "--aoc-bg: color-mix(in srgb, var(--c) 10%, var(--ha-card-background, var(--card-background-color, transparent)));",
      card: "--aoc-bg: var(--ha-card-background, var(--card-background-color)); --aoc-border: 1px solid var(--divider-color, rgba(127,127,127,.3));",
      theme: "--aoc-bg: var(--secondary-background-color, rgba(127,127,127,.08));",
      none: "--aoc-bg: transparent; --aoc-border: 1px solid var(--divider-color, rgba(127,127,127,.3));",
    };
    if (map[b]) return map[b];
    return `--aoc-bg: ${b.replace(/[;{}<>"]/g, "")};`; // własny kolor, np. #222 albo rgba(...)
  }

  _urgent(o) {
    if (!o.dispatch_by_iso) return "";
    const left = new Date(o.dispatch_by_iso) - Date.now();
    if (left < 0) return "late";
    if (left < 6 * 3600 * 1000) return "soon";
    return "";
  }

  _render() {
    if (!this.shadowRoot || !this._config) return;
    const c = this._config;
    const st = this._lastState;
    const all = st?.attributes?.order_groups || [];
    // filtr kurierów: liczniki ze wszystkich zamówień, lista po filtrze
    const counts = new Map();
    for (const o of all) {
      const k = carrierOf(o, c.filter_by);
      counts.set(k, (counts.get(k) || 0) + 1);
    }
    if (this._filter && !counts.has(this._filter)) this._filter = null;
    const orders = this._filter ? all.filter((o) => carrierOf(o, c.filter_by) === this._filter) : all;
    const settable = st?.attributes?.settable_statuses || [];
    const cur = st?.attributes?.currency;

    let body;
    if (!st) {
      body = `<div class="empty">Nie znaleziono encji <b>${esc(c.entity)}</b></div>`;
    } else if (!st.attributes?.order_groups) {
      body = `<div class="empty">Zaktualizuj integrację Allegro – brak atrybutu <b>order_groups</b></div>`;
    } else if (!orders.length) {
      body = `<div class="empty">${esc(c.empty_text)}</div>`;
    } else {
      body = orders.map((o, idx) => this._order(o, idx, settable, cur)).join("");
    }

    const total = this._filter
      ? orders.reduce((a, o) => a + (o.total || 0), 0)
      : st?.attributes?.total_value;
    const filterBar =
      c.show_filter && counts.size > 1
        ? `<div class="filters">${[[null, "Wszystkie", all.length], ...[...counts.entries()].sort((a, b) => b[1] - a[1]).map(([k, n]) => [k, k, n])]
            .map(
              ([k, label, n]) =>
                `<button class="chip${(this._filter ?? null) === k ? " on" : ""}" data-filter="${k === null ? "" : esc(k)}">${esc(label)} <span>${n}</span></button>`,
            )
            .join("")}</div>`
        : "";
    this.shadowRoot.innerHTML = `
      <style>${STYLE}</style>
      <ha-card style="--aoc-font:${Number(c.font_size) || 14}px; --aoc-img:${Number(c.image_size) || 56}px; ${this._bg()}">
        ${
          c.title
            ? `<div class="head"><span>${esc(c.title)}</span>${
                orders.length && c.show_price ? `<span class="sum">${orders.length} · ${money(total, cur)}</span>` : ""
              }</div>`
            : ""
        }
        ${filterBar}
        <div class="list">${body}</div>
      </ha-card>`;

    this.shadowRoot.querySelectorAll("button[data-filter]").forEach((btn) =>
      btn.addEventListener("click", () => {
        this._filter = btn.dataset.filter || null;
        try {
          localStorage.setItem(this._storeKey(), this._filter || "");
        } catch (e) {}
        this._render();
      }),
    );
    this.shadowRoot.querySelectorAll("select[data-order]").forEach((sel) =>
      sel.addEventListener("change", (ev) => this._setStatus(ev.target)),
    );
  }

  _order(o, idx, settable, cur) {
    const c = this._config;
    const meta = STATUS[o.status] || { icon: "mdi:help-circle", color: "#8f8f8f" };
    const urgent = this._urgent(o);

    const items = (o.items || [])
      .map((i) => {
        const href = this._link(o, i);
        const name = `${esc(i.product)}${i.quantity > 1 ? ` <b class="qty">×${i.quantity}</b>` : ""}`;
        const img =
          c.show_images
            ? i.image
              ? `<img src="${esc(i.image)}" alt="" loading="lazy">`
              : `<div class="noimg"><ha-icon icon="mdi:image-off-outline"></ha-icon></div>`
            : "";
        const inner = `${img}<div class="name">${name}${
          c.show_price && i.total != null && (o.items || []).length > 1 ? `<span class="iprice">${money(i.total, cur)}</span>` : ""
        }</div><div class="sku">${esc(i.sku)}</div>`;
        return href
          ? `<a class="item" href="${esc(href)}" target="_blank" rel="noopener">${inner}</a>`
          : `<div class="item">${inner}</div>`;
      })
      .join("");

    // status: lista do zmiany albo sama etykieta
    let status;
    if (c.show_status_select && settable.length) {
      const opts = [...settable];
      if (!opts.some((s) => s.code === o.status)) opts.unshift({ code: o.status, label: o.status_label });
      status = `<label class="status" style="--c:${meta.color}">
          <ha-icon icon="${meta.icon}"></ha-icon>
          <select data-order="${esc(o.order_id)}" data-current="${esc(o.status)}">
            ${opts
              .map((s) => `<option value="${esc(s.code)}"${s.code === o.status ? " selected" : ""}>${esc(s.label)}</option>`)
              .join("")}
          </select>
        </label>`;
    } else {
      status = `<span class="status" style="--c:${meta.color}"><ha-icon icon="${meta.icon}"></ha-icon>${esc(o.status_label)}</span>`;
    }

    const foot = [];
    if (c.show_price && o.total != null) foot.push(`<span class="price">${money(o.total, cur)}</span>`);
    if (o.dispatch_by)
      foot.push(`<span class="dispatch ${urgent}"><ha-icon icon="mdi:clock-outline"></ha-icon>nadaj do ${esc(o.dispatch_by)}</span>`);
    if (c.show_tracking && o.tracking_status)
      foot.push(
        `<span class="track" title="${esc(o.tracking_description || "")}${o.waybill ? " · " + esc(o.waybill) : ""}"><ha-icon icon="${
          TRACK_ICON[o.tracking_status] || "mdi:truck-outline"
        }"></ha-icon>${esc(o.tracking_label)}${o.tracking_at ? ` <small>${esc(o.tracking_at)}</small>` : ""}</span>`,
      );
    if (c.show_buyer && o.buyer) foot.push(`<span class="buyer"><ha-icon icon="mdi:account"></ha-icon>${esc(o.buyer)}</span>`);

    return `
      <div class="order" style="--c:${meta.color}">
        <div class="top">
          ${c.show_numbers ? `<span class="lp">${idx + 1}</span>` : ""}
          <span class="date">${esc(o.date_display)}</span>
          <span class="ship">${esc(o.shipping)}</span>
          ${status}
        </div>
        <div class="items">${items}</div>
        ${c.show_message && o.message ? `<div class="msg"><ha-icon icon="mdi:message-alert-outline"></ha-icon>${esc(o.message)}</div>` : ""}
        ${foot.length ? `<div class="foot">${foot.join("")}</div>` : ""}
      </div>`;
  }

  async _setStatus(sel) {
    const orderId = sel.dataset.order;
    const prev = sel.dataset.current;
    const status = sel.value;
    if (status === prev) return;
    sel.disabled = true;
    try {
      await this._hass.callService("allegro_orders", "set_status", { order_id: orderId, status: status.toLowerCase() });
    } catch (err) {
      sel.value = prev;
      sel.disabled = false;
      const ev = new Event("hass-notification", { bubbles: true, composed: true });
      ev.detail = { message: `Nie udało się zmienić statusu: ${err?.message || err}` };
      this.dispatchEvent(ev);
    }
  }
}

const STYLE = `
  ha-card { font-size: var(--aoc-font); overflow: hidden; }
  .head { display:flex; justify-content:space-between; align-items:baseline; padding:16px 16px 8px; font-size:1.35em; font-weight:500; }
  .head .sum { font-size:.75em; color: var(--secondary-text-color); font-weight:400; }
  .list { padding: 0 8px 8px; }
  .filters { display:flex; flex-wrap:wrap; gap:6px; padding: 0 16px 4px; }
  .chip { font: inherit; font-size:.85em; cursor:pointer; border-radius:999px; padding:4px 10px;
          border:1px solid var(--divider-color, rgba(127,127,127,.4)); background: transparent; color: var(--primary-text-color); }
  .chip span { opacity:.6; margin-left:2px; }
  .chip.on { background: var(--primary-color, #03a9f4); border-color: var(--primary-color, #03a9f4); color: var(--text-primary-color, #fff); }
  .chip.on span { opacity:.85; }
  .empty { padding: 16px; color: var(--secondary-text-color); }
  .order { border: var(--aoc-border, 0); border-left: 4px solid var(--c); border-radius: 10px; margin: 8px 0;
           padding: 8px 10px; background: var(--aoc-bg); color: var(--primary-text-color); }
  .top { display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
  .lp { min-width: 1.6em; height:1.6em; border-radius: 50%; background: var(--c); color: #fff; font-weight: 700;
        display:inline-flex; align-items:center; justify-content:center; font-size:.85em; }
  .date { font-weight:600; }
  .ship { color: var(--secondary-text-color); font-size:.9em; flex:1; min-width: 8em; }
  .status { display:inline-flex; align-items:center; gap:4px; font-weight:600; font-size:.9em;
            color: color-mix(in srgb, var(--c) 70%, var(--primary-text-color, #000));
            border:1px solid var(--c); border-radius: 999px; padding: 2px 4px 2px 8px;
            background: color-mix(in srgb, var(--c) 14%, var(--ha-card-background, var(--card-background-color, #fff))); }
  .status ha-icon { --mdc-icon-size: 1.15em; }
  .status select { background: transparent; color: inherit; font: inherit; border: 0; outline: none; cursor: pointer; padding: 2px 4px; }
  .status select option { color: var(--primary-text-color); background: var(--card-background-color); }
  .status select:disabled { opacity: .5; cursor: progress; }
  span.status { padding-right: 10px; }
  .items { margin-top: 6px; display:flex; flex-direction:column; gap:4px; }
  .item { display:grid; grid-template-columns: auto 1fr auto; align-items:center; gap:10px; color: inherit;
          text-decoration:none; border-radius: 8px; padding: 4px; }
  a.item:hover { background: rgba(127,127,127,.15); }
  .item img, .noimg { width: var(--aoc-img); height: var(--aoc-img); object-fit: contain; border-radius: 6px; background:#fff; }
  .noimg { display:flex; align-items:center; justify-content:center; color: #999; background: rgba(127,127,127,.15); }
  .name { line-height: 1.3; }
  .qty { color: var(--c); }
  .iprice { display:block; font-size:.85em; color: var(--secondary-text-color); }
  .sku { font-weight: 800; font-family: var(--code-font-family, monospace); font-size: 1.05em; white-space: nowrap; }
  .msg { margin: 6px 4px 0; padding: 6px 8px; border-radius: 6px; background: rgba(245,166,35,.15); font-style: italic;
         display:flex; gap:6px; align-items:flex-start; }
  .msg ha-icon { --mdc-icon-size: 1.1em; color: #f5a623; flex: none; }
  .foot { display:flex; flex-wrap:wrap; gap: 4px 14px; margin: 6px 4px 0; font-size:.9em; color: var(--secondary-text-color); }
  .foot ha-icon { --mdc-icon-size: 1.1em; margin-right: 3px; vertical-align: -2px; }
  .foot .price { font-weight:700; color: var(--primary-text-color); }
  .dispatch.soon { color: #f5a623; font-weight:600; }
  .dispatch.late { color: #e5484d; font-weight:700; }
`;

customElements.define("allegro-orders-card", AllegroOrdersCard);
window.customCards = window.customCards || [];
window.customCards.push({
  type: "allegro-orders-card",
  name: "Allegro – zamówienia",
  description: "Lista zamówień Allegro ze zdjęciami, SKU, statusem i śledzeniem przesyłki.",
  preview: false,
});
console.info("%c ALLEGRO-ORDERS-CARD ", "background:#ff5a00;color:#fff;font-weight:700");
