# Changelog

## [1.5.6] - 2026-12-14

- Restores automatic and timed pump control by reading the configured state sensor and falling back to the control switch when the sensor is unavailable.
- Shows the active scheduler mode in both the integration options and the filtration mode entity. Saving unrelated options no longer changes the scheduler state.
- Adds behavioral regression tests for pump control, scheduler reconciliation and filtration mode changes.

## [1.5.5] - 2026-12-14

### Reliability and controls
- Keeps pump ownership and timed-run end state when the pump entity is unknown or unavailable, and retries the stop later.
- Smart filtration no longer attempts to start the pump while its state is unknown.
- Timed filtration refuses to start when pump state cannot be determined safely.
- Applies the Options-flow filtration mode to the live scheduler before the config-entry reload.
- Updates the filtration-mode select in the safe order: scheduler first, option persistence second.
- Optional entity selectors now use suggested values and can be cleared again.

### Strip tests and notifications
- Fixes the strip-test service field names for free and total chlorine.
- Implements strip-test reminder notifications.
- Implements automatic-filtration start/finish notifications with persisted transition state.
- Removes the unsupported low-battery notification option/documentation instead of exposing a setting with no backend source.

### Dashboard
- Saves the RedOx target from Dashboard settings and resolves its number entity without automatic linking.
- Replaces invalid weather forecast requests with a single Home Assistant `weather/subscribe_forecast` subscription per weather entity.
- Unsubscribes weather forecast listeners when the card disconnects or changes weather entity.
- Clears stale journal selection state when opening a new journal entry.

## [1.5.4] - 2026-12-14

### Scheduler reliability
- Cancels the delayed startup callback when the config entry unloads, preventing stale coordinators from continuing to control the pump after reloads.
- Adds explicit shutdown guards to delayed refreshes, scheduler ticks and state callbacks.
- Persists smart-scheduler pump ownership across reloads and Home Assistant restarts.
- Persists timed-filtration start/end timestamps and pump ownership and restores the stop timer after reload/restart.
- Timed filtration now only stops a pump that Pool Pilot actually started.
- Smart-filtration cycle accounting keeps overnight windows such as 22:00 → 06:00 attached to one cycle across midnight.
- Scheduler runtime and ownership state are persisted as they change.

### Dashboard fixes
- Restores TAC, TH, CYA and water-temperature values in the Taylor balance panel using the Pool Pilot LSI sensor, with strip-test fallbacks.
- Fixes the measure button by reading its configured entity before handling the action.

### Validation
- Adds scheduler lifecycle/persistence regression coverage and Dashboard regression checks for Taylor values and the measure action.

## [1.5.3] - 2026-12-14

### Security
- Completes a broad XSS hardening pass across the bundled Pool Pilot Dashboard.
- Escapes alert titles, messages, steps, icons and pool names before HTML rendering.
- Escapes vigilance titles, summaries, reasons, advice and point details.
- Escapes entity states, attributes, configured labels and entity identifiers in control tiles.
- Escapes smart-filtration diagnostics, strip-test dates, raw measurement rows, chemistry intelligence and Taylor balance values.
- Escapes weather, UV, last-measurement, notification and history error values.
- Keeps trusted helper-generated HTML snippets as markup while escaping only their data values.

### Documentation
- Fixes README screenshot references so they match the files currently stored in `docs/screenshots/`.

### Validation
- Adds Dashboard security regression checks for user-controlled values rendered through `innerHTML`.

## [1.5.2] - 2026-12-11

### Security
- Escapes every product edit form value read from product attributes before inserting it into HTML attributes.
- Escapes the hidden product identifier used by the product editor.
- Escapes the configured Pool Pilot card title before rendering it.
- Completes the XSS hardening requested during the HACS review.

### Documentation
- HACS installation now leads with finding Pool Pilot directly in the HACS catalog.
- Custom repository installation is documented as a fallback for pre-catalog or testing use.

## [1.5.1] - 2026-12-11

### Security
- Escapes user-writable maintenance journal content before inserting it into Dashboard HTML.
- Escapes product names, brands, states, units and product identifiers rendered by the Dashboard.
- Uses trusted mapped journal colors and icons instead of accepting arbitrary values from journal entries.
- Prevents stored cross-site scripting through journal and product data rendered by `innerHTML`.

### Validation
- Includes the security changes requested during the HACS review of `hacs/default#9519`.

## [1.5.0] - 2026-12-08

### Added
- Pool Pilot Dashboard is now bundled directly with the integration under `custom_components/pool_pilot/www/`.
- Automatic static serving of the bundled dashboard card from `/pool_pilot/frontend/`.
- Automatic Lovelace resource registration in storage mode with a versioned URL for cache busting.

### Changed
- Pool Pilot is now a single HACS installation for both the backend integration and its dedicated dashboard card.
- The standalone `pool-pilot-dashboard` HACS catalog submission is no longer required.
- The integration manifest now declares the Home Assistant `http` and `lovelace` dependencies needed by the bundled frontend.
- Documentation now explains the integrated Dashboard flow and migration from the old standalone repository.

### Fixed
- Corrected the runtime `VERSION` constant from `1.4.1-beta` to `1.5.0`, so the device software version matches the release.
- Preserved compatibility with existing dashboards using `custom:pool-pilot-dashboard-card`.

## [1.4.1] - 2026-08-30

### Stable release
- Promotes the v1.4 recommendation engine and dashboard entity metadata work to stable.
- Includes all fixes requested during the HACS review before publishing the stable release.

### Added
- Recommendation engine v2 with treatment-aware chemistry logic.
- Stable entity metadata used by Pool Pilot Dashboard for automatic entity linking without relying on `entity_id` names.
- English runtime translations in `translations/en.json` for config flow, options and entity names.

### Changed
- pH recommendations now distinguish the optimal range (7.2–7.6) from the wider correction range (7.0–7.8).
- TAC recommendations now depend on the selected treatment type.
- Calcium hardness and LSI are included in water-balance recommendations.
- Structural corrections are prioritized one at a time to avoid conflicting treatments.
- Exact product quantities are only proposed when enough manufacturer dosing information is available.
- A delay is applied after a confirmed correction before proposing another structural correction.
- Chlorine recommendations now consider CYA, free chlorine and ORP together instead of converting ORP directly into product quantities.
- When free chlorine is correct but ORP is low, Pool Pilot favors diagnostics instead of automatically recommending more chlorine.
- High CYA favors unstabilized chlorine products.
- Salt pools prioritize electrolyzer output and Boost actions.
- Bromine and active oxygen recommendations use configured product dosing data.
- Algae risk alone no longer automatically triggers a shock treatment recommendation.
- Sensor display names now consistently use Home Assistant translation keys where available.

### Fixed
- Fixed `pool_pilot.set_maintenance_mode`, which previously referenced an undefined coordinator helper and could fail with `NameError`.
- Aligned the `update_strip_test` service schema with the documented `free_chlorine_slow` and `total_chlorine_slow` fields.
- Corrected the integration code owner to `@amery74`.
- Removed the unused `pypoolchem` dependency.
- Aligned the manifest version with the stable release version.
- Removed unused in-tree brand assets following HACS review guidance.

### Validation
- Automated recommendation/disinfection tests pass.
- Hassfest validation passes.
- HACS validation is currently blocked only by the custom-integration brand check; guidance has been requested on `hacs/default#9519` because `home-assistant/brands` no longer accepts custom integration brand submissions.

## [1.4.1-beta] - 2026-08-16

### Added
- Stable metadata for Pool Pilot entities so Pool Pilot Dashboard can automatically associate entities with their functional key and Pool Pilot instance independently of `entity_id` naming.

## [1.4.0-beta] - 2026-08-16

### Added
- Recommendation engine v2.
- Treatment-aware TAC targets.
- Calcium hardness and LSI recommendations.
- Structural correction prioritization and post-correction delay.
- CYA/free-chlorine/ORP decision matrix.
- Salt-pool electrolyzer and Boost prioritization.
- Manufacturer-dose based bromine and active-oxygen recommendations.

### Changed
- ORP is no longer converted directly into a chemical product quantity.
- Correct free chlorine with low ORP now triggers a diagnostic path instead of automatic chlorine addition.
- High CYA favors unstabilized products.
- Algae risk by itself no longer forces shock treatment.

## [1.3.0-beta] - 2026-08-13

### Added
- Traitement principal : Chlore, Sel / électrolyse, Brome ou Oxygène actif.
- Mesure de désinfection contrainte par traitement : ORP uniquement pour Brome et Oxygène actif ; ORP ou chlore libre pour Chlore et Sel.
- Moteur de recommandations compatible avec le traitement principal.
- Recommandations spécifiques électrolyseur / Boost pour les piscines au sel.
- Recommandations et dosages Brome / Oxygène actif basés sur les produits du Pool House.
- Exposition du type de traitement et des recommandations de traitement dans les attributs des capteurs Pool Pilot.

### Changed
- Pool Pilot ne propose plus automatiquement de chlore lent à une piscine configurée Sel, Brome ou Oxygène actif.
- Le risque d'algues privilégie désormais un renforcement compatible avec le traitement principal.

### Notes
- Le pilotage UV reste volontairement hors de cette beta et sera développé séparément après validation de cette nouvelle architecture.

## 1.2.4

- Correction du mode ORP / RedOx : une consigne RedOx dédiée est désormais utilisée et affichée à la place de la consigne de chlore libre lorsque ce mode est sélectionné.
- Ajout de l’entité `RedOx cible` réglable de 500 à 900 mV (700 mV par défaut).
- Les alertes, vigilances, recommandations et le risque d’algues utilisent désormais la cible ORP en mode RedOx.
- Conservation de la consigne chlore pour le mode « Chlore libre » et compatibilité avec les configurations existantes.

## 1.2.3

- Correctifs ciblés : Maintenance, jauge de désinfection et progression de filtration.
- La gestion du volet est retirée de l’intégration et reste exclusivement configurée dans la carte.
- Aucun changement de la structure générale de l’interface.

## 1.2.2-beta
- Mode Maintenance avec suspension des automatismes et maintien des mesures.
- Commande facultative du volet (ouvrir, arrêter, fermer, état et position).
- Progression quotidienne de filtration : réalisé, prévu, pourcentage et temps restant.
- Jauge ORP/chlore harmonisée avec la jauge pH.
- Boost électrolyseur utilisable en mode simple ou avancé.
- Enregistrement automatique des alertes et récapitulatifs dans le carnet.
- Amélioration du bouton de mesure, du logo central et de la stabilité du défilement.

## v1.2.1-beta

### Added
- Exposed the automatic-filtration placement mode as a controllable `select` entity.
- Exposed the minimum start time and maximum end time as controllable `time` entities.
- Added French entity names and translated placement states for the new controls.

### Fixed
- The Dashboard can now change centered/window placement and the authorized filtration window without reopening the integration options.
- Existing saved values remain the source of truth and are preserved during the update.

## v1.2.0-beta.1

### Added
- Explicit user choice between ORP/RedOx and free-chlorine measurement.
- Simple or advanced electrolyzer configuration.
- Optional electrolyzer production, Boost and status entities.
- Choice between centered automatic filtration and a bounded daily window.
- Detailed filtration attributes showing requested, scheduled and constrained duration.

### Fixed
- Configuration validation now requires the entity matching the selected measurement mode on new installations.
- Automatic scheduling never exceeds the user-defined filtration window.
- Existing 1.1.x installations remain compatible through defaults and option fallbacks.

## v1.1.1

### Fixed
- The filtration pump is no longer mandatory during setup.
- A read-only `binary_sensor` can now be selected separately as the pump state.
- Pool Pilot only sends commands to controllable `switch` or `input_boolean` entities.
- Setup labels and documentation now distinguish pump command from pump state.
- Version metadata and release documentation were updated.

## v1.1.0-beta.1

### Fixed
- Corrected persistence of options such as chlorine mode and minimum filtration hours.
- Existing options are no longer replaced by an empty options dictionary after saving.

### Added
- New disinfection-system selector: chlorine, ORP/RedOx, or hybrid.
- ORP-only installations can explicitly use the ORP-based chlorine estimate.
- Documentation for the optional “Start measurement” and “Last measurement” entities.
- More transparent filtration detail attributes.

## v1.0.1

### Fixed
- Harmonized filtering mode values exposed to Home Assistant: `off`, `manual`, and `auto`.
- Migrated the legacy internal value `auto_intelligent` to `auto` for Home Assistant-facing options.
- Fixed the filtering mode select that could show `unknown` on some installations.
- Removed the duplicated `auto_schedule_detail` attribute and kept the single `detail` attribute.
- Updated version metadata for the v1.0.1 maintenance release.

## v1.0.0

### Stable release
- First stable release of the Pool Pilot Home Assistant integration.
- Stable startup behavior with non-blocking initialization.
- Persistent Pool House products and maintenance data.
- Persistent strip test history.
- Notification preferences saved safely.
- Compatible with Home Assistant 2026.6+.

### Features
- Smart filtration recommendations.
- Automatic filtration scheduling.
- Water chemistry monitoring.
- Pool House product inventory.
- Product recommendation engine.
- Strip test tracking.
- Persistent notifications and mobile notify services.
- Daily summary and reminder options.
- Diagnostic sensors and attributes for Lovelace cards.

### Stability
- Fixed startup blocking caused by weather, refresh, notification, or automation tasks.
- Fixed notification service coordinator lookup.
- Fixed Home Assistant 2026.6 runtime compatibility.
- Made weather forecast refresh safe when the weather entity is unavailable.

## v0.8.30
- Introduced minimal boot mode.
- Coordinator is registered before setup work begins.
- Deferred weather refresh, timers, and auto-schedule startup tasks.

## v0.8.28
- Fixed notification preference saving on Home Assistant 2026.6.
- Protected notification services from coordinator lookup errors.
