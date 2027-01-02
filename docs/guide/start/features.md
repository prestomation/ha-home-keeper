# Features at a glance

- Tasks support 5 recurrence types. These are floating, fixed, one-off, triggered,
  and sensor-based. See [Concepts](./concepts.md).
- Home Keeper provides native Home Assistant entities. A `todo` list and an
  upcoming-tasks `calendar` and per-device entities on a task's device page.
- Home Keeper syncs the tasks of a profile to any `todo` entity as they become
  due. A completion on that list completes the task in Home Keeper.
- The bundled dashboard card `custom:home-keeper-card` has a Done button and
  inline add and edit. It supports filtering and grouping.
- A task can have a checklist of steps that you check off while you work. See
  [Task steps](../tasks/task-steps.md).
- Every notes field on a task or appliance or part or completion is Markdown
  with a live preview.
- A task can link to a Home Assistant tag so that a scan completes it. The task
  can require the scan.
- A completion can press a button or reset a helper or run a script. See
  [Completion actions](../tasks/completion-actions.md).
- The panel prints QR code labels that link to the page of an appliance or a
  task. See [QR code labels](../appliances/qr-labels.md).
- An appliance has a device page with structured metadata and optional
  tracked-date sensors. It has parts and wear items and spare-part inventory and
  documents. A CSV appliance report is available for insurance.
- Home Keeper fires a bus event for every state change and provides device
  triggers such as "Task became overdue" for the visual automation editor.
- Every data action is a `home_keeper.*` service for automations and scripts and
  voice.
- Home Keeper is localized in 17 languages and follows the Home Assistant
  language setting.
- Other integrations can contribute their own recurring tasks and stay in sync
  with completions.
