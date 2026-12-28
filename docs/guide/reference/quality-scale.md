# Quality scale

Home Keeper targets Home Assistant's
[**Platinum** integration quality scale](https://developers.home-assistant.io/docs/core/integration-quality-scale/).
The per-rule self-assessment is in
[`custom_components/home_keeper/quality_scale.yaml`](../../../custom_components/home_keeper/quality_scale.yaml).
Home Keeper runs locally, without a device, a network connection, or an external
dependency. The networking, discovery, and authentication rules are therefore exempt, and
the other rules are met. For example, the integration has strict typing, with `py.typed`
and a `mypy` check in CI against Home Assistant, and an async core with a single
coordinator.

> Error messages from services and entities use Home Assistant translation keys, under
> `exceptions` in `strings.json`. A unit test,
> `tests/unit/test_exception_translations.py`, checks that each new error can be translated.
