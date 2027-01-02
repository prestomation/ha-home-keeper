# Integrations

Other integrations can add their own tasks to Home Keeper and keep them in sync when the
tasks are completed. For example, a battery integration can add a "replace battery" task,
and a pet tracker can add a "give medicine" task.

## Known integrations

| Integration | Description | How it integrates |
|---|---|---|
| [Home Keeper - Battery Notes](https://github.com/prestomation/ha-home-keeper-battery-notes) | Glue between [Battery Notes](https://github.com/andrew-codechimp/HA-Battery-Notes) and Home Keeper | Uses the **triggered** task type. A *"Replace battery"* task is armed when a battery goes low and cleared when the battery is replaced. A completion on either side is recorded on both. |
| [Pawsistant](https://github.com/prestomation/pawsistant) | Pet-care logger for tracking recurring pet activities | Attaches floating tasks to pet care schedules such as *"medicine every 2 weeks"*. A completion in Home Keeper is logged in Pawsistant. A completion in Pawsistant completes the Home Keeper task. |
| [Home Keeper - Bambu Lab](https://github.com/prestomation/ha-home-keeper-bambu-lab) | Glue between [Bambu Lab](https://github.com/greghesp/ha-bambulab) 3D printers and Home Keeper | Uses Home Keeper's **triggered** task type to track a printer's firmware-update status as a read-only *"Update firmware: …"* task, armed when an update is available and cleared once it is installed. Optionally also creates a per-printer maintenance-task catalog (lead-screw greasing, filter replacement, and more, following Bambu Lab's own published schedule), gated on each printer's detected model. |
| [Notice Facile](https://github.com/noticefacile/ha-notice-facile) | Custom integration from a different project that finds the user manual of a device | Turn on **Add the manual link in Home Keeper** with **Configure** on the integration. Each appliance whose device has a manual then gets the link document *"User manual (Notice Facile)"*. A link that you delete does not come back. |

To see the companions that you have, open the
**[Companions](../views/settings.md#companions)** section of the **Settings** tab, which
links to the settings of each one. If you have Battery Notes without its glue integration,
Home Keeper suggests it in that section.

> **Are you writing an integration?** The developer guide,
> [docs/INTEGRATING.md](../../INTEGRATING.md), explains how to add tasks, the `source` field,
> the `home_keeper_task_completed` event, two-way completion sync, and how to register with
> `home_keeper.register_companion` and `home_keeper.register_presets`. To connect an
> integration that already exists, such as Battery Notes, see
> [docs/GLUE_INTEGRATIONS.md](../../GLUE_INTEGRATIONS.md).

> The [API reference](https://prestomation.github.io/ha-home-keeper/developer/api) lists
> every service, event, and payload.
