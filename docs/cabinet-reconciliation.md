# Cabinet session reconciliation

For an assembled cabinet whose physical door is already closed but whose database session remains open. This is administrative reconciliation, not motor recovery or proof of successful movement.

1. On site, isolate motor power and secure the door against falling. Shut down the Cabinet Pi gracefully and ensure no other workflow/device is operating this station. Wait for any in-flight request to settle. Do not rely on a UI fault banner as isolation.
2. Verify the physical door is closed and secured, the contents have been retrieved, and the session owner/authorized administrator approves closure.
3. In the web Admin UI, open Cabinet Sessions Management > Cabinet Recovery > Review cabinet recovery. Select the exact session, confirm all three statements, enter a reason and the displayed confirmation phrase.
4. Review the audit entry. Restart the Pi with motor power isolated to refresh its UI. Perform the existing hardware recovery procedure separately before any powered movement.

Only idle open sessions are eligible. Active opening/closing workflows require investigation; this feature does not cancel or replay them. Do not attest to a physical door for a detached bench setup; use the separate existing stale-test-session maintenance procedure for test-only data after verifying it is safe.

The endpoint requires an authenticated admin, session ID/UUID and exact update timestamp. The status change and maintenance event are atomic. It does not set `closed_at`, invent NFC attendance, modify motor identity, issue device commands, clear the motor journal, or remove access history. Audit history is visible in the recovery panel (latest 50), and those events are protected against normal API and Django admin deletion/editing; this is not tamper-proof database storage. Physical verification and isolation are operator attestations, not remote sensor evidence. No model migration is needed. This feature does not solve loaded endpoint reversal, physical-position sensing or the pre-existing database-before-motor ordering problem.
