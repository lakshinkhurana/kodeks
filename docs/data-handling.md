# Review data handling

KODEKS sends the pull request diff and, when available, selected architectural context from the repository to the configured AI provider for review. This can include private code. Install the GitHub App only on repositories whose code you are authorized to share with that provider, and check the provider's current terms before enabling reviews. In particular, free-tier terms may differ from paid terms, including how submitted data is used or retained.

The application logs operational events, repository identifiers, and error statuses. The durable review queue stores job identifiers and status. Completed jobs expire after seven days. Log storage and retention depend on the hosting configuration. Review the [Gemini API terms](https://aistudio.google.com/docs/terms) for provider retention and data use.
