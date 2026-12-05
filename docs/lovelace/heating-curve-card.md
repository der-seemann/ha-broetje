# Brötje heating curve Lovelace card

This standalone custom card draws the HK3 weather-compensated curve and lets a user move a point along it to inspect the theoretical flow target at an outdoor temperature. It is read-only: dragging the point only changes the local preview. It does not call HA services or write Brötje registers.

## Curve model

The preview uses the relationship visible in the supplied MK3 photo:

```text
theoretical flow = min(maximum flow, footpoint + gradient × (20°C − outdoor temperature))
```

The outdoor axis follows the MK3 convention: +20°C at the left, colder temperatures toward the right. With a footpoint of 22°C, gradient 0.9 and maximum 50°C, the preview gives 40°C at 0°C outside and reaches the cap at about −11.1°C. The green dashed line is the separate, optional live controller flow setpoint. It is not treated as the calculated curve.

This is a visualization of that formula, not a claim that every SCB firmware mode applies no additional room correction, schedule, or limit.

## Install

The JS file is packaged in `custom_components/broetje_heating/images`, which the integration already serves at `/local/broetje_heatpump`. A fresh HACS integration install therefore includes the card asset; no separate `/config/www` copy is needed.

1. Install/update ha-broetje through HACS and reload the integration so its static path is active.
2. In **Settings → Dashboards → Resources**, add `/local/broetje_heatpump/ha-broetje-heating-curve-card.js?v=1.1.1` as a JavaScript module.
3. Refresh the browser and add a manual card. The visual card editor asks for the Heizkreis; the three main parameters are discovered automatically.

For a YAML-managed dashboard, add the module under `lovelace: resources` instead of using the Resources screen. Updating the integration also updates the packaged card asset; the version query string helps the browser fetch the new asset after an update.

## Example

```yaml
type: custom:ha-broetje-heating-curve-card
zone: 3
```

The registry match uses the Brötje integration platform, its stable entity unique-ID suffixes (`zoneN_heating_curve_footpoint`, `zoneN_heating_curve_gradient`, `zoneN_max_flow_setpoint`, `zoneN_outside_temp`, and `zoneN_flow_setpoint`), and the corresponding zone device ID. If an HA install has multiple Brötje config entries with the same HK number, the visual editor stores the selected zone device ID to prevent mixing their parameters. A hand-written config with only `zone: N` is rejected as ambiguous in that case.

The card prefers Number entities where both a legacy read-only Sensor and writable Number represent the same unique ID. The card itself never writes values. If an expected entity is disabled, missing, or the user cannot read the entity registry, the card shows the issue. The **Erweitert** section in the visual editor accepts entity-ID overrides for all five inputs. Outdoor temperature and live controller target are optional; without outdoor temperature the preview starts at 0°C.

Use the mouse or touch to drag the point. Keyboard users can focus it and use arrow keys (1°C), Shift+arrow (5°C), Home (−20°C), and End (+20°C). The focused slider exposes the outdoor temperature and calculated flow through its accessible value text.

## Files and distribution

The card file ships inside the custom integration package, so it remains available to a fresh HACS install. The integration serves its `images` directory at `/local/broetje_heatpump`; adding the Lovelace resource is a one-time dashboard setup step.
