# ADR 0019: HTR weight fetch

- Status: Accepted
- Date: 2026-12-16

## Context

[ADR 0001](0001-local-only-processing.md) forbids a network or cloud call without explicit implementation approval. [ADR 0010](0010-local-greek-htr-runtime.md) chose PP-OCRv6 medium, file `medium.safetensors`, and left a weight download unapproved. `recognize` and `character-error` still read a local file and do not download it. Andu decided the fetch policy on 2026-12-16. This record is that approval. It is a change to the privacy policy in [SECURITY_AND_PRIVACY.md](../SECURITY_AND_PRIVACY.md). It does not add the fetch.

[AGENTS.md](../../AGENTS.md) rule 5 stays as written. This ADR is the explicit implementation approval that rule names. Rule 5 is not edited.

## Decision

The explicit implementation approval is exactly one user-initiated HTTPS GET of the pinned file `medium.safetensors` (PP-OCRv6 medium, Zenodo record 21788410, Apache-2.0, 63.8 MB) from `zenodo.org`. The GET is never implicit, never runs in CI, and never runs in tests. No other network or cloud call is approved. The request carries no project data. Andu runs the first fetch and confirms the file's SHA-256 against Zenodo MD5 `e3411a453ce3b9e9efae3f8631d85762` before any pin is committed. This record does not contain that SHA-256. Weights stay out of Git. Line detection uses the segmenter bundled with locked Kraken 7.1.1 and adds no second download.

**Scope.** One HTTPS GET. The host allow-list is `zenodo.org`. A redirect to any other host stops the fetch. The allow-list is not widened to follow it. The exact file URL on that record is confirmed on Andu's first fetch. This record does not invent the URL. Nothing in the product starts the GET. CI does not start it. Tests do not start it. A test may use a loopback server and synthetic bytes. That stand-in is not this GET and does not contact Zenodo.

**Pin.** The pin, when it is committed, is the SHA-256 of the bytes Andu fetched, checked against Zenodo MD5 `e3411a453ce3b9e9efae3f8631d85762`. The record states 63.8 MB. The exact byte length is part of the same confirmation and is not pinned here. An unofficial mirror digest is not a pin. The Zenodo MD5 is not a provenance `model_hash`. A later run that reads weight bytes stores `model_hash` as the `sha256:` digest of those bytes. A local file whose digest differs may still be passed to `recognize --model`. Its `model_hash` is the digest of that file, and the later fetch command labels it as not the pinned model.

**Cache.** The cache directory is outside the checkout. The default is the platform user-data directory: `$XDG_DATA_HOME/parchment-workbench/models`, or `~/.local/share/parchment-workbench/models` when `XDG_DATA_HOME` is unset, on Linux; `~/Library/Application Support/parchment-workbench/models` on macOS; `%LOCALAPPDATA%\parchment-workbench\models` on Windows. `PRW_MODEL_CACHE`, or a flag on the later `prw model` command, overrides that directory. A cache path under a known sync root is in the warning scope of [ADR 0018](0018-sync-root-warning.md). This record does not create the cache and does not call that warning.

**What is sent.** The request is a GET. It carries no project path, image bytes, reading, or operator string. No project data leaves the machine.

**Line detection.** The segmenter bundled with Kraken 7.1.1, the version locked in `uv.lock`, is the line detector's model. There is no second download. This record does not state a license or a hash for that bundled file. A separate segmentation-model download is not approved.

**What a fetch is.** A fetch is a protocol event. It has no epistemic class and it is not evidence. The card's cited Ancient Greek CER 7.21% and WER 44.03% stay citations. [Q-SCI-15](../OPEN_QUESTIONS.md#q-sci-15) still blocks an accuracy claim on a real manuscript.

## Consequences

- [ADR 0001](0001-local-only-processing.md) and [ADR 0010](0010-local-greek-htr-runtime.md) stay Accepted. Each gains an amendment note. Their earlier sentences stay in place.
- `prw model fetch` is the fetch command. `recognize`, `character-error`, and `language` still do not download weights.
- No new runtime dependency is added. The later GET uses `urllib` from the Python standard library. The reason is one pinned file and no extra client library. The license is the Python license already required by the runtime. Kraken stays in the optional `htr` group (Apache-2.0, requirement `>=7.1.0`, lock `7.1.1`). PyTorch stays a dependency of that group, not a direct project dependency. The weight license is Apache-2.0, as [ADR 0010](0010-local-greek-htr-runtime.md) records. Attribution and notices are required. Private training datasets named on the card are not redistributable.
- Only the later fetch module may import `urllib`. Solvers and `recognize` do not import it.
- Weights stay out of Git. [`.gitignore`](../../.gitignore) already lists `models/` and `*.safetensors`.
- CI does not install the `htr` group and does not fetch weights. That stays true.
- The later command, after the pin is committed, streams to a `.part` file, checks the SHA-256 and the Zenodo MD5, then atomically renames a read-only file and writes a `fetch.json` sidecar. A wrong hash, a short file, a redirect off `zenodo.org`, or an interrupted download leaves no usable cache file. Amended 2026-12-18: Andu confirmed the file. `prw model fetch` is that command. The pin lives in `prw.model_cache`. This record still does not repeat the digest. CI and tests still do not run the GET.

## Related

- [ADR 0001](0001-local-only-processing.md)
- [ADR 0010](0010-local-greek-htr-runtime.md)
- [ADR 0018](0018-sync-root-warning.md)
- [Q-SCI-14](../OPEN_QUESTIONS.md#q-sci-14)
- [Q-ENG-03](../OPEN_QUESTIONS.md#q-eng-03)
- [SECURITY_AND_PRIVACY.md](../SECURITY_AND_PRIVACY.md)
