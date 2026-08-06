# secrets/ — Controlled-distribution overlays

> **DO NOT COMMIT MATERIAL FROM THIS DIRECTORY.** Everything under
> `secrets/` is gitignored except this README, `.gitkeep`, and any
> `*.example.yaml` template stripped of restricted content.

## Purpose

JIHAD's open-source compliance mappings (under
`docs/system/standards/`) carry placeholders for any standard text
that is *not* freely redistributable. The overlay tooling under
`tools/` splices in the official text from a customer-supplied
overlay file held under this directory.

## Files

| File | Status | Purpose |
|------|--------|---------|
| `stanag_4404_overlay.yaml` | gitignored | NATO-RESTRICTED — Edition 3 official rule text |
| `stanag_4404_overlay.example.yaml` | tracked | Documentation template (no restricted text) |

## Overlay file shape

See the per-tool docstring for the authoritative schema:

* STANAG 4404 → `tools/apply_stanag_4404_overlay.py`

Each overlay file declares:
1. Its target standard (`schema: jihad.standards.<std>.overlay`)
2. The edition / classification it represents
3. A `rule_text_map` from JIHAD's `STANAG-4404-<family>-<n>` ids to
   the official text + clause number

## Workflow

```
# 1. Customer NATO POC delivers overlay file (CUI / RESTRICTED channel)
cp <delivered>/stanag_4404_overlay.yaml secrets/

# 2. Validate shape (no output, exits 0 on success)
python3 tools/apply_stanag_4404_overlay.py \
    --base docs/system/standards/stanag_4404_munitions_safety.yaml \
    --overlay secrets/stanag_4404_overlay.yaml \
    --check --strict

# 3. Build the combined YAML for the certified deliverable
python3 tools/apply_stanag_4404_overlay.py \
    --base docs/system/standards/stanag_4404_munitions_safety.yaml \
    --overlay secrets/stanag_4404_overlay.yaml \
    --out build/cert_pack/stanag_4404_combined.yaml
```

## Air-gap guarantee

The overlay tool is pure file-in / file-out — zero network access,
zero internet fetch. Safe to run on an air-gapped certification host.
