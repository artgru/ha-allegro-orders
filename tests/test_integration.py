"""Testy end-to-end z zamockowanym Allegro API."""

from __future__ import annotations

import time
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.allegro_orders.const import DOMAIN

AUTH = "https://allegro.pl/auth/oauth"
API = "https://api.allegro.pl"

ORDER = {
    "id": "29b6a6e0-aaaa",
    "buyer": {"login": "kupujacy1"},
    "messageToSeller": "Proszę o fakturę | NIP 123",
    "status": "READY_FOR_PROCESSING",
    "fulfillment": {"status": "NEW"},
    "delivery": {
        "method": {"id": "x", "name": "Allegro Paczkomaty InPost"},
        "pickupPoint": {"name": "TOR01M"},
        "smart": True,
        "time": {"dispatch": {"from": "2026-11-15T10:00:00Z", "to": "2026-11-16T14:00:00Z"}},
    },
    "lineItems": [
        {
            "offer": {"id": "18859203327", "name": "Vivanco 47022 adapter SCART", "external": {"id": "P1-0042"}},
            "quantity": 2,
            "price": {"amount": "19.99", "currency": "PLN"},
            "boughtAt": "2026-11-15T13:20:00.000Z",
        },
        {
            "offer": {"id": "18859203328", "name": "Kabel bez SKU"},
            "quantity": 1,
            "boughtAt": "2026-11-15T13:20:00.000Z",
        },
    ],
    "updatedAt": "2026-11-15T13:25:00.000Z",
}

CREDS = {"client_id": "cid", "client_secret": "secret", "user_agent": "TPM/1.0 (+test)"}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def no_shipments(aioclient_mock):
    """Domyślnie zamówienia nie mają jeszcze przesyłek; oferty mają zdjęcie."""
    aioclient_mock.get(f"{API}/order/checkout-forms/29b6a6e0-aaaa/shipments", json={"shipments": []})
    aioclient_mock.get(
        f"{API}/sale/product-offers/18859203327",
        json={"images": ["https://a.allegroimg.com/original/11aa/abc"]},
    )
    aioclient_mock.get(f"{API}/sale/product-offers/18859203328", status=404, json={})
    yield


@pytest.fixture(autouse=True)
def fast_sleep():
    async def _no_sleep(_):
        return None

    with patch("custom_components.allegro_orders.api.asyncio.sleep", _no_sleep):
        yield


async def test_full_flow_and_sensor(hass: HomeAssistant, aioclient_mock) -> None:
    import asyncio
    approved = asyncio.Event()

    async def _wait(_):
        await approved.wait()

    sleep_patch = patch("custom_components.allegro_orders.api.asyncio.sleep", _wait)
    sleep_patch.start()
    aioclient_mock.post(
        f"{AUTH}/device?client_id=cid",
        json={
            "device_code": "dev123",
            "user_code": "ABC-DEF",
            "verification_uri": "https://allegro.pl/skojarz-aplikacje",
            "verification_uri_complete": "https://allegro.pl/skojarz-aplikacje?code=ABCDEF",
            "expires_in": 3600,
            "interval": 5,
        },
    )
    aioclient_mock.post(
        f"{AUTH}/token",
        json={"access_token": "acc1", "refresh_token": "ref1", "expires_in": 43199},
    )
    aioclient_mock.get(f"{API}/me", json={"id": "123456", "login": "Outlet_Test"})
    aioclient_mock.get(f"{API}/order/checkout-forms", json={"checkoutForms": [ORDER], "count": 1})

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDS)
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["description_placeholders"]["code"] == "ABC-DEF"
    assert "code=ABCDEF" in result["description_placeholders"]["url"]
    approved.set()
    await hass.async_block_till_done()
    sleep_patch.stop()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    assert result["title"] == "Outlet_Test"
    await hass.async_block_till_done()

    # device_code poll poszedł z basic auth i właściwym grantem
    token_calls = [c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/token")]
    assert "device_code=dev123" in token_calls[0][2]
    assert token_calls[0][3]["Authorization"].startswith("Basic ")

    state = hass.states.get("sensor.allegro_zamowienia")
    assert state is not None, hass.states.async_entity_ids()
    assert state.state == "1"
    orders = state.attributes["orders"]
    assert len(orders) == 2
    first = orders[0]
    assert first["sku"] == "P1-0042"
    assert first["product"] == "Vivanco 47022 adapter SCART"
    assert first["shipping"] == "Allegro Paczkomaty InPost"
    assert first["quantity"] == 2
    assert first["date_display"]  # lokalna data
    assert orders[1]["sku"] == "BRAK_SKU"
    assert state.attributes["items"] == 3
    assert first["price"] == 19.99 and first["total"] == 39.98
    assert orders[1]["price"] is None and orders[1]["total"] is None
    assert state.attributes["total_value"] == 39.98
    assert first["message"] == "Proszę o fakturę | NIP 123"
    groups = state.attributes["order_groups"]
    assert len(groups) == 1 and len(groups[0]["items"]) == 2
    assert groups[0]["skus"] == ["P1-0042", "BRAK_SKU"] and groups[0]["total"] == 39.98
    assert groups[0]["items"][0]["image"] == "https://a.allegroimg.com/s128/11aa/abc"
    assert groups[0]["items"][1]["image"] is None

    # zapytanie o zamówienia: filtry + nagłówki
    order_call = [c for c in aioclient_mock.mock_calls if "checkout-forms" in str(c[1]) and "shipments" not in str(c[1]) and "product-offers" not in str(c[1]) and "/fulfillment" not in str(c[1])][-1]
    q = str(order_call[1])
    assert "fulfillment.status=NEW" in q and "fulfillment.status=PROCESSING" in q
    assert "status=READY_FOR_PROCESSING" in q
    assert order_call[3]["User-Agent"] == "TPM/1.0 (+test)"
    assert order_call[3]["Authorization"] == "Bearer acc1"


async def test_refresh_and_reauth(hass: HomeAssistant, aioclient_mock) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="123456",
        title="Outlet_Test",
        data={**CREDS, "token": {"access_token": "old", "refresh_token": "r_old", "expires_at": time.time() - 10}},
    )
    entry.add_to_hass(hass)
    aioclient_mock.post(f"{AUTH}/token", json={"access_token": "new", "refresh_token": "r_new", "expires_in": 43199})
    aioclient_mock.get(f"{API}/order/checkout-forms", json={"checkoutForms": []})

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.data["token"]["refresh_token"] == "r_new"  # rotacja zapisana
    assert hass.states.get("sensor.allegro_zamowienia").state == "0"
    assert entry.state is config_entries.ConfigEntryState.LOADED

    # refresh token unieważniony → reauth
    await hass.config_entries.async_unload(entry.entry_id)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "token": {**entry.data["token"], "expires_at": 0}}
    )
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{AUTH}/token", status=400, json={"error": "invalid_grant"})
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is config_entries.ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert any(f["context"]["source"] == "reauth" for f in flows)


async def test_options(hass: HomeAssistant, aioclient_mock) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="1", title="x",
        data={**CREDS, "token": {"access_token": "a", "refresh_token": "r", "expires_at": time.time() + 9999}},
    )
    entry.add_to_hass(hass)
    aioclient_mock.get(f"{API}/order/checkout-forms", json={"checkoutForms": [ORDER]})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "settings"})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"fulfillment_statuses": ["sent"], "settable_statuses": ["sent"], "only_paid": False, "max_orders": 10, "scan_interval_minutes": 15},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    # ORDER ma status NEW → po zmianie filtra na SENT lista pusta (filtr lokalny też działa)
    assert hass.states.get("sensor.allegro_zamowienia").state == "0"
    q = str([c for c in aioclient_mock.mock_calls if "checkout-forms" in str(c[1]) and "shipments" not in str(c[1]) and "product-offers" not in str(c[1]) and "/fulfillment" not in str(c[1])][-1][1])
    assert "fulfillment.status=SENT" in q and "READY_FOR_PROCESSING" not in q


async def test_card_template(hass: HomeAssistant, aioclient_mock) -> None:
    import yaml
    from pathlib import Path
    from homeassistant.helpers.template import Template

    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="1", title="x",
        data={**CREDS, "token": {"access_token": "a", "refresh_token": "r", "expires_at": time.time() + 9999}},
    )
    entry.add_to_hass(hass)
    aioclient_mock.get(f"{API}/order/checkout-forms", json={"checkoutForms": [ORDER]})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    card = yaml.safe_load((Path(__file__).parent.parent / "examples/karta_zamowienia.yaml").read_text())
    out = Template(card["content"], hass).async_render(parse_result=False)
    print(out)
    assert "**P1-0042**<br>**BRAK_SKU**" in out and "**×2**" in out and "39,98 zł" in out
    assert out.count("<ha-icon ") == 1  # jedno zamówienie = jeden wiersz
    assert "Kabel bez SKU" in out
    assert '<img src="https://a.allegroimg.com/s128/11aa/abc"' in out


async def test_flow_without_profile_scope(hass: HomeAssistant, aioclient_mock) -> None:
    import base64, json
    jwt = "x." + base64.urlsafe_b64encode(json.dumps({"user_name": "777"}).encode()).decode().rstrip("=") + ".sig"
    aioclient_mock.post(f"{AUTH}/device?client_id=cid", json={"device_code": "d", "user_code": "U", "verification_uri_complete": "u", "expires_in": 60, "interval": 5})
    aioclient_mock.post(f"{AUTH}/token", json={"access_token": jwt, "refresh_token": "r", "expires_in": 43199})
    aioclient_mock.get(f"{API}/me", status=403, json={"errors": [{"code": "AccessDenied"}]})
    aioclient_mock.get(f"{API}/order/checkout-forms", json={"checkoutForms": []})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDS)
    await hass.async_block_till_done()
    if result["type"] is not FlowResultType.CREATE_ENTRY:
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    assert result["result"].unique_id == "777"


async def _setup_with_order(hass, aioclient_mock):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="1", title="x",
        data={**CREDS, "token": {"access_token": "a", "refresh_token": "r", "expires_at": time.time() + 9999}},
    )
    entry.add_to_hass(hass)
    aioclient_mock.get(f"{API}/order/checkout-forms", json={"checkoutForms": [ORDER]})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_set_status_service(hass: HomeAssistant, aioclient_mock) -> None:
    await _setup_with_order(hass, aioclient_mock)
    url = f"{API}/order/checkout-forms/29b6a6e0-aaaa/fulfillment"
    aioclient_mock.put(url, status=204)
    await hass.services.async_call(
        DOMAIN, "set_status", {"order_id": "29b6a6e0-aaaa", "status": "processing"}, blocking=True
    )
    call = [c for c in aioclient_mock.mock_calls if c[0] == "PUT"][-1]
    import json
    assert json.loads(call[2]) == {"status": "PROCESSING"}
    assert call[3]["Content-Type"] == "application/vnd.allegro.public.v1+json"


async def test_status_select(hass: HomeAssistant, aioclient_mock) -> None:
    await _setup_with_order(hass, aioclient_mock)
    order_sel = "select.allegro_wybrane_zamowienie"
    status_sel = "select.allegro_status_zamowienia"
    st = hass.states.get(order_sel)
    assert st is not None, hass.states.async_entity_ids("select")
    assert st.state == "—"
    assert hass.states.get(status_sel).state == "unavailable"
    label = [o for o in st.attributes["options"] if "P1-0042" in o][0]
    assert "BRAK_SKU" in label and "Kabel bez SKU" in label  # jedno zamówienie, oba produkty
    await hass.services.async_call("select", "select_option", {"entity_id": order_sel, "option": label}, blocking=True)
    assert hass.states.get(status_sel).state == "Nowe"

    aioclient_mock.put(f"{API}/order/checkout-forms/29b6a6e0-aaaa/fulfillment", status=204)
    await hass.services.async_call(
        "select", "select_option", {"entity_id": status_sel, "option": "W realizacji"}, blocking=True
    )
    put = [c for c in aioclient_mock.mock_calls if c[0] == "PUT"]
    assert len(put) == 1 and '"PROCESSING"' in put[0][2]


async def test_set_status_forbidden(hass: HomeAssistant, aioclient_mock) -> None:
    from homeassistant.exceptions import HomeAssistantError
    await _setup_with_order(hass, aioclient_mock)
    aioclient_mock.put(f"{API}/order/checkout-forms/29b6a6e0-aaaa/fulfillment", status=403, json={"errors": []})
    with pytest.raises(HomeAssistantError, match="orders:write"):
        await hass.services.async_call(
            DOMAIN, "set_status", {"order_id": "29b6a6e0-aaaa", "status": "sent"}, blocking=True
        )


async def test_options_reauth(hass: HomeAssistant, aioclient_mock) -> None:
    entry = await _setup_with_order(hass, aioclient_mock)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "reauth"})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reauth_started"
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    reauth = [f for f in flows if f["context"]["source"] == "reauth"]
    assert reauth and reauth[0]["step_id"] == "reauth_confirm"


async def test_status_select_limited(hass: HomeAssistant, aioclient_mock) -> None:
    entry = await _setup_with_order(hass, aioclient_mock)
    hass.config_entries.async_update_entry(entry, options={"settable_statuses": ["processing"]})
    await hass.async_block_till_done()
    order_sel, status_sel = "select.allegro_wybrane_zamowienie", "select.allegro_status_zamowienia"
    label = [o for o in hass.states.get(order_sel).attributes["options"] if "P1-0042" in o][0]
    await hass.services.async_call("select", "select_option", {"entity_id": order_sel, "option": label}, blocking=True)
    st = hass.states.get(status_sel)
    # bieżący (Nowe) + dozwolony (W realizacji); bez Anulowane
    assert st.attributes["options"] == ["Nowe", "W realizacji"], st.attributes["options"]
    assert st.state == "Nowe"
    aioclient_mock.put(f"{API}/order/checkout-forms/29b6a6e0-aaaa/fulfillment", status=204)
    await hass.services.async_call("select", "select_option", {"entity_id": status_sel, "option": "Nowe"}, blocking=True)
    assert not [c for c in aioclient_mock.mock_calls if c[0] == "PUT"]  # bez zmiany


async def test_status_sticks_while_allegro_lags(hass: HomeAssistant, aioclient_mock) -> None:
    from datetime import timedelta
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    await _setup_with_order(hass, aioclient_mock)  # Allegro cały czas zwraca NEW (opóźnienie)
    order_sel, status_sel = "select.allegro_wybrane_zamowienie", "select.allegro_status_zamowienia"
    label = [o for o in hass.states.get(order_sel).attributes["options"] if "P1-0042" in o][0]
    await hass.services.async_call("select", "select_option", {"entity_id": order_sel, "option": label}, blocking=True)
    aioclient_mock.put(f"{API}/order/checkout-forms/29b6a6e0-aaaa/fulfillment", status=204)
    await hass.services.async_call("select", "select_option", {"entity_id": status_sel, "option": "W realizacji"}, blocking=True)
    assert hass.states.get(status_sel).state == "W realizacji"
    calls_before = len([c for c in aioclient_mock.mock_calls if "checkout-forms" in str(c[1]) and c[0] == "GET"])
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=25))
    await hass.async_block_till_done()
    calls_after = len([c for c in aioclient_mock.mock_calls if "checkout-forms" in str(c[1]) and c[0] == "GET"])
    assert calls_after > calls_before  # opóźnione odświeżenie się wykonało
    assert hass.states.get(status_sel).state == "W realizacji"  # mimo starego statusu z API
    sensor_rows = hass.states.get("sensor.allegro_zamowienia").attributes["orders"]
    assert all(r["status"] == "PROCESSING" for r in sensor_rows)


async def test_tracking(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/sale/product-offers/18859203327", json={"images": []})
    aioclient_mock.get(f"{API}/sale/product-offers/18859203328", json={"images": []})
    aioclient_mock.get(
        f"{API}/order/checkout-forms/29b6a6e0-aaaa/shipments",
        json={"shipments": [{"id": "s1", "waybill": "6200001", "carrierId": "INPOST", "carrierName": "InPost"}]},
    )
    aioclient_mock.get(
        f"{API}/order/carriers/INPOST/tracking",
        json={"carrierId": "INPOST", "waybills": [{"waybill": "6200001", "trackingDetails": {"statuses": [
            {"occurredAt": "2026-12-14T08:00:00Z", "code": "PENDING", "description": "Przygotowana"},
            {"occurredAt": "2026-12-14T12:00:00Z", "code": "IN_TRANSIT", "description": "Nadana w paczkomacie"},
        ]}}]},
    )
    await _setup_with_order(hass, aioclient_mock)
    groups = hass.states.get("sensor.allegro_zamowienia").attributes["order_groups"]
    g = groups[0]
    assert g["waybill"] == "6200001" and g["carrier"] == "InPost"
    assert g["tracking_status"] == "IN_TRANSIT" and g["tracking_label"] == "W drodze" and g["tracking_description"] == "Nadana w paczkomacie"
    track_call = [c for c in aioclient_mock.mock_calls if "tracking" in str(c[1])][0]
    assert "waybill=6200001" in str(track_call[1])


async def test_tracking_forbidden_does_not_break(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/sale/product-offers/18859203327", json={"images": []})
    aioclient_mock.get(f"{API}/sale/product-offers/18859203328", json={"images": []})
    aioclient_mock.get(f"{API}/order/checkout-forms/29b6a6e0-aaaa/shipments", status=403, json={})
    await _setup_with_order(hass, aioclient_mock)
    st = hass.states.get("sensor.allegro_zamowienia")
    assert st.state == "1" and st.attributes["order_groups"][0]["tracking_status"] is None


async def test_images_forbidden_does_not_break(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API}/order/checkout-forms/29b6a6e0-aaaa/shipments", json={"shipments": []})
    aioclient_mock.get(f"{API}/sale/product-offers/18859203327", status=403, json={})
    await _setup_with_order(hass, aioclient_mock)
    st = hass.states.get("sensor.allegro_zamowienia")
    assert st.state == "1" and st.attributes["order_groups"][0]["items"][0]["image"] is None


async def test_card_served(hass: HomeAssistant, aioclient_mock, hass_client) -> None:
    from homeassistant.setup import async_setup_component
    assert await async_setup_component(hass, "http", {})
    await _setup_with_order(hass, aioclient_mock)
    client = await hass_client()
    resp = await client.get("/allegro_orders/allegro-orders-card.js")
    assert resp.status == 200
    assert "allegro-orders-card" in await resp.text()
    attrs = hass.states.get("sensor.allegro_zamowienia").attributes
    assert [s["code"] for s in attrs["settable_statuses"]] == ["PROCESSING", "READY_FOR_SHIPMENT", "SENT"]
    assert attrs["order_groups"][0]["dispatch_by_iso"]
