# KomaBeat maintenance

This repository is a public, offline editing tool. Keep production work in a separate private directory.

- Read README.md and the relevant page in docs/ before editing. Preserve existing shotdesk/1 and komabeat/1 files. Explicitly version incompatible changes.
- Never add actual client footage, character references, likenesses, model weights, production manifests, personal account details, approval records, raw analytics, credentials, caches or rendered reviews. Use synthetic fixtures from examples/demo.py or the tests. Do not copy private stories, names, links or prompts into issues, tests, PRs or logs.
- Keep the Python core usable offline with Python 3.9+, ffmpeg and ffprobe. Stage composition and RIFE are optional. Keep the browser controller offline. Avoid network calls, credentials, new services, publication and background jobs.
- Edit page.html, editor.js, shotdesk.js and style.css for the storyboard. Rebuild the tracked blank KomaBeat.html with node batch.cjs blank and a fresh temporary output path. Never distribute a bundle with embedded user media.
- Preserve frame units, sample accuracy, cut boundaries, review warnings and the distinction between draft, master and an approved handoff. Treat local media as untrusted. Use subprocess argument lists, validated relative paths and non-overwriting outputs.
- Run python3 verify.py before proposing a merge. For optional features, exercise the relevant dependency path or describe the gap. Include tests and docs for user-facing behavior.
- Inspect staged names, the full diff and git diff --cached --check. Keep commits small. Report actual commands, versions, skips, results and residual risks. Use a branch and reviewable PR for owner-requested changes. Publish or merge only within the owner's authorization.
