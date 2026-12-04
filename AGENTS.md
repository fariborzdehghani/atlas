# Project instructions

- Implement general fixes using the request, authorized evidence, and established domain rules. Keep question wording, expected answers, customer records, document identifiers, and source positions out of production decision logic.
- Use specific incidents as regression tests. Exercise the same mechanism on a different case so the fix addresses the underlying behavior across questions, documents, and providers.
- Complete any chat evidence checks before answer generation. Stream the model’s answer directly. Do not add post-generation review, citation validation or rebinding, or a revision pass for generated chat answers.

## Installer and updater packages

- Launch the packaging pipeline in the background and report that it started. Leave monitoring to the user. Do not attach to its output, read build logs, check process or artifact status, or wait for completion. Resume packaging follow-up only after the user contacts you about the run.
