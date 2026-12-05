# Beta 5 release readiness — 2026-12-05

## Candidate and publication status

- Candidate manifest version: `0.16.0-beta.5`.
- Source candidate: branch `codex/beta4-live-baseline-20261202`; it includes the live Beta 4 baseline, Beta 5 integration changes, the approved HK2/BMS additions, and all three heating-curve-card commits from PR #11.
- Publication target is the user's fork `der-seemann/ha-broetje`. PR #12 was merged normally to fork `main` as `8b78cd822d7ef8abe3b3e0250ab234b6c87e29da`; this is the exact target of prerelease `v0.16.0-beta.5` (https://github.com/der-seemann/ha-broetje/releases/tag/v0.16.0-beta.5), published 2026-12-05 08:23:59 UTC. The configured upstream `henrywiechert/ha-broetje` is a separate, older release lineage: `main` `d5a46f63ad08168fffd86cf8164c6947ba87c19d`, dated 2026-10-30, manifest `v0.4.15`; the branches share ancestor `1ff7e5b` and have diverged. No upstream merge was made; this release preserves the fork's newer code and version line.
- PR #10, “Preserve CU return temperature precision,” was verified against its current diff and closed as superseded. The two-decimal special display is not retained: the register remains decoded at 0.01 °C, while the HA sensor rounds CU return temperature to one decimal place, matching CU flow temperature. A focused regression test covers both the retained register scale and the displayed value.
- PR #11's three card commits are included in PR #12 and in the released candidate; PR #11 was closed as superseded. PR #12's merge has no configured GitHub status checks; it was reported `CLEAN` and `MERGEABLE` before normal merge.

## Live HA state and source parity

Production HA is running manifest version `0.16.0-beta.5`. After the Core restart authorized for this deployment on 2026-12-05, strict-TLS SHA-256 comparison found all 26 non-cache integration files byte-identical to this candidate, including the packaged card asset. The card and all deployed integration files are represented in the candidate.

The registered static path returns the curve card from HA:

- URL path: `/local/broetje_heatpump/ha-broetje-heating-curve-card.js`
- Registered resource: `/local/broetje_heatpump/ha-broetje-heating-curve-card.js?v=1.1.1`
- HTTP: `200`, content type `text/javascript`, 25,270 bytes
- SHA-256: `78c41e0e96dc853b6851d803381ee22672d264a41ac62ee74105f48e1ec55b52`

The candidate source removes `zone3_heating_curve_gradient` from generated Sensor definitions. After the restart, the old sensor ID is absent from both active states and the entity registry; only `number.garten_broetje_hk1_heizkreis_3_heizkurve_steilheit` remains for register `1698`. Live Number values and read status:

| Entity | Value | Address | Read status |
|---|---:|---:|---|
| `number.garten_broetje_hk1_heizkreis_3_vorlaufsollwert_fest` | 40.0 | 1672 | `ok` |
| `number.garten_broetje_hk1_heizkreis_3_heizkurve_steilheit` | 0.9 | 1698 | `ok` |
| `number.garten_broetje_hk1_heizkreis_3_heizkurve_fusspunkt` | 22.0 | 1699 | `ok` |

The CU return temperature sensor reports `33.0 °C` with read status `ok`, displayed to one decimal place. HK2 controls 1160/1186/1187 are generated with the copied HK3 bounds, but live reads return the device's no-data sentinel (`unknown`); the corresponding HK2 sensors are unavailable. This confirms HA exposure, not active HK2 hardware support. BMS 21024/21028/21030 controls are absent from runtime states because the manual BMS feature is not enabled. Their creation and feature gate are covered by offline tests.

Automation states did not change across restart (41 on, 16 off, 46 unavailable); Kangoo entities and charging flags were unchanged and off. Startup logged transient Modbus timeouts and exception 10 for an optional register; HK3 reads subsequently settled to status `ok`. No physical Modbus register writes were made. The authorized restart completed; no further restart is part of this deployment.

## Register 1698 and duplicate-entity change

The candidate continues to expose register 1698 as one writable Number entity, with manufacturer scale and range `0.1`, `0–4`, step `0.1`. The Sensor definition for the same key is omitted. Regression coverage asserts that the Number remains and that the legacy sensor is not built; other HK3 read-only aliases remain available. The full suite passes: 30 tests and 3 subtests; the focused optional IWR suite passes 13 tests. Ruff, formatting, JSON parsing, and diff checks passed.

## 1104 scale review

No scale change was made. The read-only live samples on 2026-12-02 were consistent with the separate manufacturer fields in Zones X12:

- 20:56 UTC: register `2128` (zone 3 room temperature), raw `205`, decoded `20.5 °C` at scale `0.1`.
- 20:57 UTC: register `2129` (zone 3 measured room temperature), raw `1880`, decoded `18.8 °C` at scale `0.01`.
- Excel rows 95–96 specify these different factors for the two adjacent fields. Proposed patch `05ca28b` would apply `0.01` to the first field and decode raw `205` as `2.05 °C`, inconsistent with the source row and live value.

Register `1104` is the zone 1 counterpart of `2128`; its `0.1` scale is retained. The adjacent measured-temperature field uses its separately specified `0.01` scale. No register was written during this review.

## Remaining unsupported or unvalidated scope

The Beta 5 catalog records source rows without automatically creating entities or polling for catalog-only items. These unresolved items are not safe generic Number/Select controls:

| Item | Exact scope | Current treatment / reason |
|---|---|---|
| Zone schedule and timestamp data | 372 manufacturer entries, `OCTET_STRING` | Catalog only; structured encoding/decoding contract is missing. |
| Buffer schedule data | `7508`, `7518`, `7528`, `7538`, `7548`, `7558`, `7568` | Catalog only; `OCTET_STRING`, no verified codec. |
| Cooling flow setpoint CP280 | 12 zone rows in `Zones X12` | Catalog only. The Excel mapping conflicts with the older parameter list’s reserved range `981–1099`; a newer BLW manual documents CP280/281 values but does not settle the zone-to-address mapping. |
| Alternative Modbus mapping | `12` / AP059 | Not exposed; behavior and effect on the active protocol mapping are not established. |
| Discovery table reset | `200` | Not exposed as an entity or service; it is a destructive command. |
| BMS values with incomplete manufacturer bounds/guards | `21024` “Ersatz-Temperatursollwert”, `21028` “Zweiten Rücklauffühler aktivieren”, `21030` “Maximale Kesselleistung bei maximalen Brennereinstellungen” | Implemented as BMS-manual-opt-in controls using user-selected limits: 21024 Number 0–99 °C at signed int16 scale 0.01; 21028 explicit Off/On select; 21030 Number 0–99 kW at uint16 scale 0.1. These bounds are user choices, not manufacturer-validated ranges. There is no per-sensor presence check for 21028; the user must verify sensor installation before selecting On. No device write validation was done. Six other bounded BMS controls remain feature-gated and use the typed write path. |
| HK2 values recorded as R/W by the workbook | `1160` “Heizkreis 2 Vorlaufsollwert (fest)”, `1186` “Heizkreis 2 Heizkurve Steilheit”, `1187` “Heizkreis 2 Heizkurve Fußpunkt” | Implemented as zone-discovery-gated Number controls with the same manufacturer-manual bounds and steps as corresponding HK3 controls: 7–100 °C / 0.01, 0–4 / 0.1, and 15–90 °C / 0.1. This source behavior does not depend on prior local entity disablement. Fixed-flow and footpoint retain legacy read-only aliases like HK3; slope is Number-only. No device write validation was done. |
| Metadata gaps | `305–339`, `343–349`; workbook row `438` | No reliable parameter metadata for the ranges; row 438 is blank. No entity is inferred. |

The Excel audit also identifies reserved/source-only rows and raw optional-module parameters that remain read-only. Their row-level dispositions are in the project workspace record `worklog/ha-broetje-excel-vs-live-audit-2026-12-02.md` and matrix `worklog/data/ha-broetje-gtw08-register-audit-2026-12-02.csv`. Register `7012` / NP281 is now in the candidate as a cascade-gated Number based on GTW-08 Spec Tab. 46 (`UINT16`, hours, `1–9999`); the workbook’s four-byte declaration still conflicts, so the implementation choice is source-backed but not hardware-write validated.

No real-device write test has been performed for the new HK2/HK3, BMS, or cascade controls. In particular, the BMS ranges 0–99 are integration-side user-selected bounds, not manufacturer-validated operational limits. Passing code tests and HA entity creation do not establish device write behavior. Beta 5 was published with these limitations documented; validate device writes and manufacturer limits before broadening these controls in a later release.
