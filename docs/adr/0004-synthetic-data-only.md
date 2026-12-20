# ADR-0004: Synthetic patient data only

- **Status:** Accepted
- **Date:** 2026-12-20
- **Enforced by:** ADR-0010 (the importer refuses non-Synthea patients)

## Context

Health data is among the most sensitive personal data (HIPAA in the US, GDPR
Article 9 in the EU, and similar laws elsewhere). This is a personal research
project with no ethics approval and no data-protection agreement.

## Decision

- The system **never** stores real patient data.
- Demo and load-test data are generated with
  [Synthea](https://synthetichealth.github.io/synthea/), which produces realistic
  FHIR R4 patient histories.
- The system is still built *as if* it handled real data: every record view
  is audited, the audit log is tamper-evident, and access control is planned.

## Consequences

- ✅ The project can be public on GitHub and demoed freely.
- ✅ Synthea output is FHIR, which exercises the interoperability layer.
- ⚠️ Synthetic distributions may not match a real hospital's load. The report
  must state this as a threat to validity.
