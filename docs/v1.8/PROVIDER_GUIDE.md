# Adding a provider

This planning draft describes the workflow. The documentation owner will replace it with a runnable example using the merged API before v1.8 ships.

1. Check whether the URL already returns file bytes. Ordinary file URLs use the direct path. Add a provider only when a host needs extra handling.
2. Document the supported domains, official download flow, expected errors, session requirements and whether a browser is needed. Use an authorized public API where available.
3. Implement resolution in one host module. Accept injected services, respect cancellation and return the transfer description. Leave file writes and retries to the worker.
4. Register the provider explicitly. Test exact hosts, subdomains, lookalike domains, mixed case and URLs with the host name in a query or path.
5. Add offline success and error fixtures. Verify the scanner, queue and relevant CLI behavior, then check the installed package can import the provider.
6. Update supported hosts, requirements and any limitations. Include reproduction steps and test evidence in the pull request.

## Required worked example before release

Use a fictional host under `.example`, a fake HTTP response and a small test that resolves a URL without network access. Show the exact file paths, imports, registration entry, expected result, failure handling and test command. Run the example against the final code. Remove this draft notice once verified.
