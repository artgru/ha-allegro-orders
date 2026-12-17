"""Koordynator – cykliczne pobieranie zamówień."""

from __future__ import annotations

from datetime import timedelta
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import AllegroAuthError, AllegroClient, AllegroError, AllegroForbidden
from .const import (
    CONF_FULFILLMENT,
    CONF_MAX_ORDERS,
    CONF_ONLY_PAID,
    CONF_SCAN_MINUTES,
    DEFAULT_FULFILLMENT,
    DEFAULT_MAX_ORDERS,
    DEFAULT_ONLY_PAID,
    DEFAULT_SCAN_MINUTES,
    DOMAIN,
    FULFILLMENT_LABELS,
)

_LOGGER = logging.getLogger(__name__)

PENDING_SECONDS = 180
SHIPMENTS_CACHE_SECONDS = 600
IMAGE_CACHE_SECONDS = 24 * 3600  # zdjęcie oferty zmienia się rzadko
IMAGE_SIZE = "s128"  # miniatura z CDN Allegro (zamiast /original/)  # lista przesyłek zamówienia zmienia się rzadko

# Statusy śledzenia Allegro – opis i ikona do karty
TRACKING_LABELS = {
    "PENDING": "Nadana – czeka na kuriera",
    "IN_TRANSIT": "W drodze",
    "RELEASED_FOR_DELIVERY": "Wydana do doręczenia",
    "OUT_FOR_DELIVERY": "Wydana do doręczenia",
    "AVAILABLE_FOR_PICKUP": "Czeka na odbiór przez kupującego",
    "NOTICE_LEFT": "Awizo",
    "DELIVERED": "Doręczona",
    "RETURNED": "Zwrócona",
    "ISSUE": "Problem z przesyłką",
}


class AllegroOrdersCoordinator(DataUpdateCoordinator[list[dict[str, Any]]]):
    """Pobiera zamówienia i spłaszcza je do listy pozycji (produkt + SKU)."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: AllegroClient) -> None:
        minutes = int(entry.options.get(CONF_SCAN_MINUTES, DEFAULT_SCAN_MINUTES))
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=max(1, minutes)),
        )
        self.client = client
        # order_id → (nowy status, do kiedy go trzymać). Allegro pokazuje zmieniony status
        # na liście zamówień z opóźnieniem – bez tego select „cofał się” po zmianie.
        self._pending: dict[str, tuple[str, float]] = {}
        # order_id → (przesyłki, kiedy pobrane)
        self._shipments: dict[str, tuple[list[dict[str, Any]], float]] = {}
        self._tracking_disabled = False
        # offer_id → (url miniatury lub None, kiedy pobrane)
        self._images: dict[str, tuple[str | None, float]] = {}
        self._images_disabled = False

    def set_pending_status(self, order_id: str, status: str) -> None:
        """Po udanej zmianie: od razu pokaż nowy status i trzymaj go, aż Allegro go potwierdzi."""
        self._pending[order_id] = (status, time.monotonic() + PENDING_SECONDS)
        if self.data is not None:
            self.async_set_updated_data(self._apply_pending([dict(r) for r in self.data]))

    def _apply_pending(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        now = time.monotonic()
        api_status = {r["order_id"]: r["status"] for r in rows}
        for oid, (status, until) in list(self._pending.items()):
            if now > until or api_status.get(oid) == status:
                del self._pending[oid]  # Allegro już potwierdziło albo minął czas
        for r in rows:
            pending = self._pending.get(r["order_id"])
            if pending:
                r["status"] = pending[0]
                r["status_label"] = FULFILLMENT_LABELS.get(pending[0], pending[0])
        return rows

    async def _async_update_data(self) -> list[dict[str, Any]]:
        opts = self.config_entry.options
        try:
            forms = await self.client.get_orders(
                fulfillment=[str(x).upper() for x in opts.get(CONF_FULFILLMENT, DEFAULT_FULFILLMENT)],
                only_paid=bool(opts.get(CONF_ONLY_PAID, DEFAULT_ONLY_PAID)),
                max_orders=int(opts.get(CONF_MAX_ORDERS, DEFAULT_MAX_ORDERS)),
            )
        except AllegroAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except AllegroError as err:
            raise UpdateFailed(str(err)) from err
        rows = flatten_orders(forms)
        if not self._tracking_disabled:
            try:
                await self._add_tracking(rows)
            except AllegroForbidden as err:
                # brak uprawnienia do przesyłek – lista zamówień działa dalej bez śledzenia
                _LOGGER.warning("Allegro: śledzenie przesyłek wyłączone: %s", err)
                self._tracking_disabled = True
            except AllegroError as err:
                _LOGGER.debug("Allegro: nie udało się pobrać śledzenia: %s", err)
        if not self._images_disabled:
            try:
                await self._add_images(rows)
            except AllegroForbidden as err:
                _LOGGER.warning("Allegro: zdjęcia ofert wyłączone (brak uprawnienia do ofert): %s", err)
                self._images_disabled = True
        return self._apply_pending(rows)

    async def _add_images(self, rows: list[dict[str, Any]]) -> None:
        now = time.monotonic()
        for offer_id in dict.fromkeys(r["offer_id"] for r in rows if r.get("offer_id")):
            cached = self._images.get(offer_id)
            if cached and now - cached[1] < IMAGE_CACHE_SECONDS:
                continue
            try:
                url = await self.client.get_offer_image(offer_id)
            except AllegroForbidden:
                raise
            except AllegroError as err:
                # np. oferta usunięta – nie pytaj o nią przy każdym odświeżeniu
                _LOGGER.debug("Allegro: zdjęcie oferty %s: %s", offer_id, err)
                url = None
            if url:
                url = url.replace("/original/", f"/{IMAGE_SIZE}/")
            self._images[offer_id] = (url, now)
        for r in rows:
            r["image"] = (self._images.get(r.get("offer_id")) or (None, 0))[0]

    async def _add_tracking(self, rows: list[dict[str, Any]]) -> None:
        now = time.monotonic()
        order_ids = list(dict.fromkeys(r["order_id"] for r in rows))
        # zapomnij zamówienia, których już nie ma na liście
        self._shipments = {k: v for k, v in self._shipments.items() if k in order_ids}
        for oid in order_ids:
            cached = self._shipments.get(oid)
            if cached and now - cached[1] < SHIPMENTS_CACHE_SECONDS:
                continue
            self._shipments[oid] = (await self.client.get_shipments(oid), now)

        by_carrier: dict[str, list[str]] = {}
        for shipments, _ in self._shipments.values():
            for sh in shipments:
                if sh.get("waybill") and sh.get("carrierId"):
                    by_carrier.setdefault(sh["carrierId"], []).append(sh["waybill"])
        tracking: dict[str, dict[str, Any]] = {}
        for carrier, waybills in by_carrier.items():
            try:
                tracking.update(await self.client.get_tracking(carrier, waybills))
            except AllegroForbidden:
                raise
            except AllegroError as err:
                _LOGGER.debug("Allegro: śledzenie %s: %s", carrier, err)

        for r in rows:
            shipments = (self._shipments.get(r["order_id"]) or ([], 0))[0]
            sh = shipments[-1] if shipments else None  # najnowsza przesyłka zamówienia
            if not sh:
                continue
            r["waybill"] = sh.get("waybill")
            r["carrier"] = sh.get("carrierName") or sh.get("carrierId")
            statuses = (tracking.get(str(sh.get("waybill"))) or {}).get("statuses") or []
            if statuses:
                last = max(statuses, key=lambda x: x.get("occurredAt") or "")
                code = last.get("code") or ""
                at = _local(last.get("occurredAt"))
                r["tracking_status"] = code
                r["tracking_label"] = TRACKING_LABELS.get(code) or last.get("description") or code
                r["tracking_description"] = last.get("description")  # oryginalny opis przewoźnika
                r["tracking_at"] = at.strftime("%d.%m %H:%M") if at else None


def _local(ts: str | None):
    if not ts:
        return None
    parsed = dt_util.parse_datetime(ts)
    return dt_util.as_local(parsed) if parsed else None


def flatten_orders(forms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Jedna pozycja listy = jeden produkt w zamówieniu."""
    rows: list[dict[str, Any]] = []
    for form in forms:
        delivery = form.get("delivery") or {}
        method = (delivery.get("method") or {}).get("name") or "—"
        pickup = (delivery.get("pickupPoint") or {}).get("name")
        dispatch_to = _local(((delivery.get("time") or {}).get("dispatch") or {}).get("to"))
        status = (form.get("fulfillment") or {}).get("status") or ""
        buyer = (form.get("buyer") or {}).get("login") or ""
        message = (form.get("messageToSeller") or "").strip() or None
        for item in form.get("lineItems") or []:
            offer = item.get("offer") or {}
            sku = ((offer.get("external") or {}).get("id") or "").strip()
            bought = _local(item.get("boughtAt") or form.get("updatedAt"))
            qty = int(item.get("quantity") or 1)
            price = item.get("price") or {}
            try:
                unit = round(float(price.get("amount")), 2)
            except (TypeError, ValueError):
                unit = None
            rows.append(
                {
                    "order_id": form.get("id"),
                    "date": bought.isoformat() if bought else None,
                    "date_display": bought.strftime("%d.%m %H:%M") if bought else "",
                    "product": offer.get("name") or "",
                    "offer_id": offer.get("id"),
                    "image": None,
                    "sku": sku or "BRAK_SKU",
                    "quantity": qty,
                    "price": unit,
                    "total": round(unit * qty, 2) if unit is not None else None,
                    "currency": price.get("currency") or "PLN",
                    "shipping": method,
                    "pickup_point": pickup,
                    "smart": bool(delivery.get("smart")),
                    "dispatch_by": dispatch_to.strftime("%d.%m %H:%M") if dispatch_to else None,
                    "dispatch_by_iso": dispatch_to.isoformat() if dispatch_to else None,
                    "status": status,
                    "status_label": FULFILLMENT_LABELS.get(status, status),
                    "buyer": buyer,
                    "message": message,
                    "waybill": None,
                    "carrier": None,
                    "tracking_status": None,
                    "tracking_label": None,
                    "tracking_description": None,
                    "tracking_at": None,
                }
            )
    rows.sort(key=lambda r: r["date"] or "", reverse=True)
    return rows


ORDER_KEYS = (
    "order_id", "date", "date_display", "shipping", "pickup_point", "smart",
    "dispatch_by", "dispatch_by_iso", "status", "status_label", "buyer", "message", "currency",
    "waybill", "carrier", "tracking_status", "tracking_label", "tracking_description", "tracking_at",
)
ITEM_KEYS = ("product", "sku", "quantity", "price", "total", "offer_id", "image")


def group_orders(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Jedno zamówienie = jeden wpis z listą produktów (`items`); kolejność jak w `rows`."""
    groups: dict[str, dict[str, Any]] = {}
    for r in rows:
        g = groups.get(r["order_id"])
        if g is None:
            g = {k: r.get(k) for k in ORDER_KEYS}
            g["items"] = []
            groups[r["order_id"]] = g
        g["items"].append({k: r.get(k) for k in ITEM_KEYS})
    for g in groups.values():
        totals = [i["total"] for i in g["items"] if i["total"] is not None]
        g["total"] = round(sum(totals), 2) if totals else None
        g["quantity"] = sum(i["quantity"] for i in g["items"])
        g["skus"] = [i["sku"] for i in g["items"]]
    return list(groups.values())
