# ADR 0021: Export omits actor strings by default

- Status: Accepted
- Date: 2026-12-20

## Context

[Q-PRI-02](../SECURITY_AND_PRIVACY.md#q-pri-02) asked whether exports must be able to omit operator names. Names in decisions and sidecars identify who recorded evidence. They are also personal data in a bundle that may be shared. The stored actor string on this checkout is `local-operator`. [Q-PRD-01](../OPEN_QUESTIONS.md#q-prd-01) closed with no role field. Andu accepted D12 on 2026-12-16: exports omit actor strings by default, with an opt-in switch to include them. This record is that privacy-policy decision. It does not write an export.

## Decision

Exports omit actor strings by default. An opt-in switch includes them.

The omitted fields are `ValidationDecision.actor`, `StatusEvent.actor`, `ScholarlyRestoration.actor`, `operator_id`, `session_id`, and `ProtocolException.recorded_by`. Omission drops those fields from the exported records. Stored project rows stay unchanged.

The default bundle states that actor strings are omitted. The opt-in bundle states that actor strings are included. The switch name is a later public-API choice.

Actor strings stay stored. This record does not add an operator name field.

## Consequences

- [Q-PRI-02](../OPEN_QUESTIONS.md#q-pri-02) is closed.
- P8 export follows this rule. Until an export writer exists, this checkout still writes no bundle.
- A reader of a default bundle cannot recover who recorded a decision from the bundle alone.
- [ADR 0012](0012-export-types.md) stays Accepted. Export types are unchanged.

## Related

- [Q-PRI-02](../SECURITY_AND_PRIVACY.md#q-pri-02)
- [SECURITY_AND_PRIVACY.md](../SECURITY_AND_PRIVACY.md)
- [ADR 0012](0012-export-types.md)
- [Q-PRD-01](../OPEN_QUESTIONS.md#q-prd-01)
