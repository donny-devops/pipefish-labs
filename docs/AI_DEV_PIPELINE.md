# AI-Assisted Development Pipeline

```
Issue labeled `ai-feature`  ->  AI Feature Agent proposes a PR
        -> CI + security checks run on the PR (tests, CodeQL, Trivy, gitleaks, ...)
        -> You review and merge
        -> Push to main triggers the Cloudflare deploy (pipefishlabs.io)
```

Deployment stays on Cloudflare Workers (`wrangler.jsonc`, `.github/workflows/deploy.yml`).

## One-time setup

1. **Secret `GEMINI_API_KEY`** (Settings > Secrets and variables > Actions): required.
2. **Secret `AGENT_PR_TOKEN`** (optional but recommended): a fine-grained PAT or GitHub App
   token with Contents and Pull requests write. PRs opened with the default `GITHUB_TOKEN`
   do **not** trigger other workflows, so without this the PR gets no CI checks.
3. **Variable `AI_MODEL`** (optional): overrides the default model in `scripts/ai_feature_agent.py`.
4. **Branch protection on `main`**: require pull request review and the status checks you
   trust (Python SDK Test Suite, CodeQL, Site Build & Deploy / build). This is the approval gate.
5. Create labels `ai-feature` and `ai-generated`.
6. Actions settings: allow GitHub Actions to create pull requests.

## Using it

Open an issue describing the feature, then add the `ai-feature` label (needs write access).
Or run **Actions > AI Feature Agent > Run workflow** and type the request.

## Guardrails

- Only users with write access can trigger it. Issue text is treated as untrusted.
- `PromptGuardrail` rejects injection patterns before any model call; PII is redacted.
- The model returns search/replace edits only, applied all-or-nothing.
- Path allowlist: `sdk/ tests/ docs/ examples/ demo/ ...` plus a few root content files.
- Never editable: `.github/`, `scripts/`, `security/`, `infra/`, `terraform/`, `src/`, deploy
  and package config, secrets, `CNAME`, `_headers`, `_redirects`.
- Existing unit tests must pass before the PR is opened.
- The agent never pushes to `main` and never deploys.

## Codespaces

**Code > Codespaces > Create codespace on main.** `.devcontainer/devcontainer.json` installs
Python 3.11, Node 22, `gh`, and the dev dependencies.

```
make test         # Python tests
make build-site   # build dist/
make preview      # wrangler dev
```

## Netlify

Not used: the site deploys to Cloudflare. To add Netlify later, add a `netlify.toml` and
connect the repo in the Netlify UI.
