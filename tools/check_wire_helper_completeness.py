#!/usr/bin/env python3
"""
tools/check_wire_helper_completeness.py — Rule #55 Wire-Helper Field Completeness gate

For every helper registered in `WIRE_HELPER_REGISTRY.yaml`:

  1. Parse the source TypeScript interface to extract its field set.
  2. Parse the helper return-object body to extract the keys it forwards.
  3. Compute missing = interface_fields − helper_keys.
  4. For each missing field: verify it is listed in `missing_fields` with
     a rationale + remove_by_session.
  5. Any un-declared missing field is a fresh Rule #55 violation.

Founded 2026-06-04 (J-RULE-AUDIT-2026-06-04). F55 ⇒ autothrottle
silent drop on `buildRunRequestPayload`.

Wider-scope expansion 2026-06-04 (J-R7.RULE55.2, D3 closure). F55
sibling ⇒ `lift_drag_ratio` silent drop inside `useSimStore.runSim`'s
inline `guidance_params` IIFE — invisible to the founding gate because
the gate only inspected `export function`-style helpers. The expansion
adds a second helper kind:

  helper_kind: function    (default — `export function NAME(...) {...}`)
  helper_kind: inline_iife (the `const NAME = (() => {...})()` pattern
                            used by the params builders inside Vue store
                            methods; field-by-field key copies live in
                            the IIFE body)

The IIFE extractor walks the typed `const NAME: T = (() => {...})()`
declaration, finds the immediately-following IIFE body, and pulls
every `target.<key> = source.<src>` assignment (the canonical
forwarding shape used by guidance_params + control_params + etc.) on
top of the literal-key shape the function variant already handles.

Third-scope expansion 2026-06-05 (J-R7.RULE55.6, D6 closure / XZ-206).
F55 grand-sibling ⇒ `controlParams` `??` composition over 6 sub-
builders (threeLoopParams ?? pidParams ?? lqrParams ?? indiParams
?? smcParams ?? lmpcParams) — invisible to BOTH the `function`
extractor AND the `inline_iife` extractor because the composition
site itself is a bare nullish-coalesce chain of identifiers (no
return literal, no IIFE body, no `??` in the operand side). The
expansion adds a third helper kind:

  helper_kind: composition (the `const NAME : T | null = A ?? B ?? C;`
                            pattern where each operand is itself a
                            sub-builder of the SAME interface; the
                            composition is mutually exclusive — at
                            runtime exactly one operand is non-null
                            and the rest are null. The interface
                            coverage requirement is that the UNION
                            of fields forwarded by ALL sub-builders
                            equals the full interface, NOT that each
                            sub-builder covers everything by itself.)

The composition extractor walks the chain, discovers each sub-builder
by name, and routes each sub-builder through whichever existing
extractor matches its shape (IIFE → `extract_inline_iife_keys`,
ternary-with-object-literal → `extract_inline_conditional_keys`).
The final key set is the union over all sub-builders.

Fourth-scope expansion 2026-06-29 (J-GNC-LIVELAB-WIRE-GUARD). F55
grand-grand-sibling ⇒ `buildCurrentRequest` in `GncFlowView.vue` — the
largest (~1086-line) + most-patched wire helper in the project — was
invisible to ALL THREE existing extractors because it is a plain
(non-exported) Vue `<script setup>` function that builds a MUTABLE
accumulator (`const req: RunRequest = {...}; req.x = ...; return req;`)
rather than a `return { ... }` literal, an IIFE, or a `??` composition.
Historically every J-GNC-LIVELAB-PARITY silent drop lived here and was
caught only by an operator noticing a dead knob. The expansion adds a
fourth helper kind:

  helper_kind: vue_function (the `function NAME(...): T { const acc =
                             {...literal...}; acc.<key> = ...; return acc; }`
                             builder shape; keys harvested from the initial
                             literal + every `<acc>.<key> =` assignment
                             SCOPED to the returned accumulator)

Honest scope (Rule #38): all four parsers are regex-based extractors
sufficient for the founding 4 entries (`RunRequest` →
`buildRunRequestPayload`, `GuidanceParams` / `NavigationParams` /
`AllocationParams` → inline IIFEs in `useSimStore.runSim`, and
`ControlParams` → composition over 6 sub-builders). A future
enhancement should switch to a real TS AST library (e.g. typescript-
language-server bridge or tree-sitter-typescript) when more wire
helpers come under Rule #55.

Modes:
  --report   Emit findings, exit 0 (advisory).
  --check    Exit 1 on fresh missing-field violations.
  --json     Machine-readable manifest.

@req SR-RULE55-001 Rule #55 — Wire-Helper Field Completeness
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY = REPO_ROOT / "docs" / "system" / "WIRE_HELPER_REGISTRY.yaml"


def extract_ts_interface_fields(source: Path, interface_name: str) -> set[str]:
    """Pull field names out of `export interface X { ... }`.

    Handles optional (`?:`) markers + trailing modifiers; skips
    nested type declarations and inline comments.
    """
    if not source.exists():
        return set()
    text = source.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"export\s+interface\s+{re.escape(interface_name)}(?:\s+extends\s+\S+)?\s*\{{(.+?)\n\}}",
        re.DOTALL,
    )
    match = pattern.search(text)
    if not match:
        return set()
    raw_body = match.group(1)
    # ── J-R7.RULE55.2 — strip both `//` line comments AND `/*...*/`
    # block comments from the body BEFORE the char-by-char field
    # extractor walks it. The founding parser only handled `/*...*/`
    # via a post-hoc `re.sub(r'//.*', '', line)` on each accumulated
    # line, which works when a single `//` rest trails a field on its
    # own line but fails when several `//` lines + a JSDoc precede a
    # field — the cleaned line still contains stray comment text and
    # `re.match(r'(\w+)\s*\??\s*:')` misses the actual identifier.
    # We pre-strip both comment shapes into position-stable whitespace
    # so the downstream char-loop and regex see only declarations.
    def _strip_ts_comments(s: str) -> str:
        out: list[str] = []
        i = 0
        in_str: str | None = None
        while i < len(s):
            ch = s[i]
            nxt = s[i + 1] if i + 1 < len(s) else ""
            if in_str is not None:
                if ch == "\\" and i + 1 < len(s):
                    out.append(ch)
                    out.append(s[i + 1])
                    i += 2
                    continue
                if ch == in_str:
                    in_str = None
                out.append(ch)
                i += 1
                continue
            if ch == "/" and nxt == "/":
                # Line comment — blank until newline.
                while i < len(s) and s[i] != "\n":
                    out.append(" ")
                    i += 1
                continue
            if ch == "/" and nxt == "*":
                # Block comment — blank until `*/` (or EOF).
                start = i
                i += 2
                out.append("  ")
                while i + 1 < len(s) and not (s[i] == "*" and s[i + 1] == "/"):
                    out.append("\n" if s[i] == "\n" else " ")
                    i += 1
                if i + 1 < len(s):
                    out.append("  ")
                    i += 2
                continue
            if ch in ("'", '"', "`"):
                in_str = ch
            out.append(ch)
            i += 1
        return "".join(out)

    body = _strip_ts_comments(raw_body)
    fields: set[str] = set()
    depth = 0
    current = ""
    for ch in body:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        if ch == ";" and depth == 0:
            line = current.strip()
            if line:
                tok = re.match(r"(\w+)\s*\??\s*:", line)
                if tok:
                    fields.add(tok.group(1))
            current = ""
        else:
            current += ch
    return fields


def extract_helper_keys(source: Path, function_name: str) -> set[str]:
    """Pull `key:` literals out of the helper's return-object body."""
    if not source.exists():
        return set()
    text = source.read_text(encoding="utf-8")
    # Match `export function NAME(...): X { ... return { ... }; }` —
    # heuristic: find the function, then scan its body for `return {`.
    fn_pattern = re.compile(
        rf"export\s+function\s+{re.escape(function_name)}\b.+?return\s*\{{(.+?)\}};",
        re.DOTALL,
    )
    match = fn_pattern.search(text)
    if not match:
        return set()
    body = match.group(1)
    # Extract identifier keys (the simple key shorthand or `key:` syntax).
    # Avoid matching nested object keys by depth-tracking.
    keys: set[str] = set()
    depth = 0
    cursor = 0
    while cursor < len(body):
        ch = body[cursor]
        if ch == "{" or ch == "[":
            depth += 1
        elif ch == "}" or ch == "]":
            depth -= 1
        if depth == 0:
            # Look for `<ident>:` at this position
            tok = re.match(r"\s*//[^\n]*\n", body[cursor:])
            if tok:
                cursor += tok.end()
                continue
            tok = re.match(r"\s*/\*.*?\*/", body[cursor:], re.DOTALL)
            if tok:
                cursor += tok.end()
                continue
            tok = re.match(r"\s*(\w+)\s*:", body[cursor:])
            if tok:
                keys.add(tok.group(1))
                cursor += tok.end()
                continue
        cursor += 1
    return keys


def extract_inline_iife_keys(source: Path, const_name: str) -> set[str]:
    """Pull forwarded keys out of an inline IIFE builder body.

    Matches the canonical store-method pattern used by the four params
    builders inside `useSimStore.runSim`:

        const NAME: TypeRef | null = (() => {
            ...
            if (X.foo != null && ...) gp.foo = X.foo;
            if (X.bar != null && ...) gp.bar = X.bar;
            return Object.keys(gp).length ? gp : null;
        })();

    The extractor locates the IIFE body via the typed-const-with-
    immediately-invoked-arrow opener (`const NAME ... = (() => {`),
    then walks the body and pulls every `<target>.<key> =` assignment
    where `<target>` is a locally-declared object literal accumulator
    (in practice the builders all use a single 2-3 char identifier
    like `gp`, `pp`, `np`, `ap`, `out`). The match is permissive: any
    `<ident>.<key> =` (or compound `+=`/`??=`) inside the body counts,
    because the alternative — tracking which identifier is the
    accumulator — would require a real AST. The trade-off is that an
    incidental local-variable mutation (`tmp.x = ...`) could register
    as a "forwarded key"; in practice the builders only ever mutate
    the single accumulator, so the heuristic is sound (and the
    SchemaPair gate above catches any case where the accumulator
    keys deviate from the source interface).

    Also accepts the **spread-shorthand** form used by
    `useSimStore.runSim`'s `navigationParams` builder, which writes
    the keys via spread literals rather than dot-assignment:

        const NAME: T | null = noise || qDiag || rDiag
            ? {
                ...(noise ? { sensor_noise_multipliers: noise } : {}),
                ...(qDiag ? { ekf_q_diag: qDiag } : {}),
                ...(rDiag ? { ekf_r_diag: rDiag } : {}),
              }
            : null;

    Each `{ key: value }` literal inside a `...(cond ? { ... } : {})`
    spread is treated as one forwarded key.

    Honest scope (Rule #38): regex-only, two patterns supported. If
    a future builder uses a different shape (Object.assign,
    Object.fromEntries, etc.) it needs a new sub-extractor +
    `helper_kind` variant — registering it in the registry without
    the matching extractor is a noisy advisory failure (the gate
    reports the full interface as missing), which is the right
    failure mode (operator notices, fixes the gate before the
    registry).
    """
    if not source.exists():
        return set()
    text = source.read_text(encoding="utf-8")
    # Find: `const NAME ... = (() => {`  ⇒  start of the IIFE body
    # The type annotation between NAME and `=` is permissive: any
    # characters except `=` (to stop at the assignment), no newlines
    # in the type to keep the match local.
    opener = re.compile(
        rf"const\s+{re.escape(const_name)}\b[^=]*=\s*\(\(\s*\)\s*=>\s*\{{",
    )
    m = opener.search(text)
    if not m:
        return set()
    # Walk from the opening `{` to the matching closing `}` (depth-balanced),
    # taking care to skip nested template literals + string literals + comments
    # so we do not count braces / dots inside them.
    start = m.end() - 1  # position of the opening `{`
    depth = 0
    cursor = start
    body_start = start + 1
    body_end = -1
    in_string: str | None = None  # tracks ', ", or ` delimiter
    in_line_comment = False
    in_block_comment = False
    while cursor < len(text):
        ch = text[cursor]
        nxt = text[cursor + 1] if cursor + 1 < len(text) else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            cursor += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                cursor += 2
                continue
            cursor += 1
            continue
        if in_string is not None:
            if ch == "\\":  # escape
                cursor += 2
                continue
            if ch == in_string:
                in_string = None
            cursor += 1
            continue
        # not in string / comment
        if ch == "/" and nxt == "/":
            in_line_comment = True
            cursor += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            cursor += 2
            continue
        if ch in ("'", '"', "`"):
            in_string = ch
            cursor += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                body_end = cursor
                break
        cursor += 1
    if body_end < 0:
        return set()
    body = text[body_start:body_end]
    # ── J-R7.RULE55.2 — strip comments BEFORE running the assignment +
    # spread regexes. The char-by-char body extractor above already
    # tracks string/comment state during the brace-depth walk, but the
    # regex pass below would otherwise match commented-out assignments
    # like `// gp.lift_drag_ratio = ...` as "forwarded keys". This
    # would mask a fresh defect (operator comments out a forwarded key
    # for debugging and forgets to restore it) — the exact F55 hazard.
    # Strip block + line comments to a literal whitespace replacement
    # so the regex match indices stay stable.
    def _strip_comments(s: str) -> str:
        out_chars: list[str] = []
        i = 0
        in_string: str | None = None
        while i < len(s):
            ch = s[i]
            nxt = s[i + 1] if i + 1 < len(s) else ""
            if in_string is not None:
                if ch == "\\":
                    out_chars.append(ch)
                    if i + 1 < len(s):
                        out_chars.append(s[i + 1])
                    i += 2
                    continue
                if ch == in_string:
                    in_string = None
                out_chars.append(ch)
                i += 1
                continue
            if ch == "/" and nxt == "/":
                # Line comment — replace each char with a space until newline.
                while i < len(s) and s[i] != "\n":
                    out_chars.append(" ")
                    i += 1
                continue
            if ch == "/" and nxt == "*":
                # Block comment — replace each char with a space until `*/`.
                while i + 1 < len(s) and not (s[i] == "*" and s[i + 1] == "/"):
                    out_chars.append(" " if s[i] != "\n" else "\n")
                    i += 1
                if i + 1 < len(s):
                    out_chars.append(" ")
                    out_chars.append(" ")
                    i += 2
                continue
            if ch in ("'", '"', "`"):
                in_string = ch
            out_chars.append(ch)
            i += 1
        return "".join(out_chars)

    body = _strip_comments(body)
    keys: set[str] = set()
    # Pattern A: `<ident>.<key> =` (or `+=`, `??=`, `||=`, `*=`, `/=`).
    # We require the assignment operator to be `=` (or compound-assign)
    # immediately after the key + optional whitespace, to avoid matching
    # equality comparisons (`foo.bar === x`).
    assign_pat = re.compile(
        r"(?<![\w.])([A-Za-z_$][\w$]*)\.([A-Za-z_$][\w$]*)\s*(?:\+|-|\*|/|%|\?\?|\|\||\&\&)?=(?!=)",
    )
    for am in assign_pat.finditer(body):
        target, key = am.group(1), am.group(2)
        # Skip TS type annotations: `const out: simApi.SomeType = {};`
        # The regex matches `simApi.SomeType =` and would otherwise add
        # `SomeType` as a forwarded key — but here `simApi.SomeType`
        # is the TYPE of `out`, not an assignment target. Look back from
        # the target identifier to the immediately-preceding non-space
        # char: if it is `:`, this is a TS type annotation, skip.
        # (J-R7.RULE55.6 — small Rule #15 root-cause fix; before this
        # patch every IIFE-style helper that contained
        # `const out: ApiRequest = {};` registered `ApiRequest` as an
        # extra key. Benign because the gate only fails on missing
        # fields, but ugly + risk of masking a real future drop.)
        look = am.start() - 1
        while look >= 0 and body[look] in " \t":
            look -= 1
        if look >= 0 and body[look] == ":":
            continue
        # Skip self-reference assignments like `gp.foo = guidanceSpec.foo`
        # where the target itself is also a `<source>.<key>` pattern (right-
        # hand side ⇒ field-of-source, NOT a forwarded key on the target).
        # We need a more careful filter: only count assignments where the
        # `<target>.<key>` is on the LEFT of `=`. The regex above already
        # requires the assignment-op suffix, so any match IS a left-hand
        # side. But we still want to skip cases where the target is a
        # *source* container (e.g. `guidanceSpec.foo = ...` would be a
        # mutation of the input, not a forwarded key on an accumulator).
        # Heuristic: accumulators are short (≤ 4 chars) and typically use
        # convention names. Sources are longer descriptive identifiers.
        # We keep ALL matches and rely on the missing-fields contract to
        # surface false positives in the report (which is the safer
        # failure direction — extra "forwarded" keys are harmless, dropped
        # keys are the actual F55 hazard).
        _ = target  # accumulator identifier; not enforced
        keys.add(key)
    # Pattern B: spread-shorthand `...(cond ? { key: value } : {})`.
    # Walk the body looking for `{ <ident>:` literals inside
    # `...(...? {...} : {...})` spreads. The simple sub-pattern is to
    # find every `{ <ident>: <value>` initialiser at depth 1 inside
    # the body (the IIFE body itself is depth 0; the spread-literal
    # object is depth 1). We approximate this by scanning for the
    # exact shape used by the navigationParams builder + variants:
    #     ...(<expr> ? { <key1>: <val>, ... } : {})
    # Regex: opening `{`, then any number of `<key>:` declarations.
    # J-R7.RULE55.6 — replaced the inline `[^)]*` regex with the shared
    # `_extract_spread_keys` helper that is paren-balanced + string-
    # aware. The old regex bailed on the first `)` of any nested call
    # inside the condition (e.g. `Number.isFinite(tl.kA)`), which is
    # exactly the shape of every spread inside the 5 ternary-shaped
    # controlParams sub-builders. The helper fixes this for both the
    # `inline_iife` Pattern B path AND the new `inline_conditional`
    # path used by composition sub-builders.
    keys |= _extract_spread_keys(body)
    return keys


def _extract_spread_keys(body: str) -> set[str]:
    """Walk ``body`` for ``...(cond ? { keys } : {})`` spreads.

    Paren-balanced + string-aware so nested calls inside ``cond``
    (the canonical case is ``Number.isFinite(tl.kA)``) do not break
    the match the way the old ``[^)]*`` regex did. The truthy-branch
    object literal is then scanned for ``<key>:`` declarations using
    the same shallow regex pass the founding extractor used.

    Returns the set of keys discovered across all spreads in ``body``.
    """
    keys: set[str] = set()
    i = 0
    n = len(body)
    while i < n - 3:
        if body[i : i + 4] != "...(":
            i += 1
            continue
        # Walk paren depth from the `(` to find the matching `)`.
        start = i + 3
        j = start
        depth = 0
        in_string: str | None = None
        while j < n:
            ch = body[j]
            if in_string is not None:
                if ch == "\\":
                    j += 2
                    continue
                if ch == in_string:
                    in_string = None
                j += 1
                continue
            if ch in ("'", '"', "`"):
                in_string = ch
                j += 1
                continue
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if j >= n:
            # No matching `)` — bail.
            i += 1
            continue
        spread_expr = body[start + 1 : j]
        # Locate the FIRST `?` that is not `??` or `?.` at top-level.
        qmark = -1
        k = 0
        in_string = None
        s_depth_p = 0
        s_depth_b = 0
        s_depth_c = 0
        while k < len(spread_expr):
            ch = spread_expr[k]
            nxt = spread_expr[k + 1] if k + 1 < len(spread_expr) else ""
            if in_string is not None:
                if ch == "\\":
                    k += 2
                    continue
                if ch == in_string:
                    in_string = None
                k += 1
                continue
            if ch in ("'", '"', "`"):
                in_string = ch
                k += 1
                continue
            if ch == "(":
                s_depth_p += 1
            elif ch == ")":
                s_depth_p -= 1
            elif ch == "[":
                s_depth_b += 1
            elif ch == "]":
                s_depth_b -= 1
            elif ch == "{":
                s_depth_c += 1
            elif ch == "}":
                s_depth_c -= 1
            elif (
                ch == "?"
                and s_depth_p == 0
                and s_depth_b == 0
                and s_depth_c == 0
                and nxt not in ("?", ".")
            ):
                qmark = k
                break
            k += 1
        if qmark < 0:
            i = j + 1
            continue
        # Find `{` after `?` (skipping whitespace).
        k = qmark + 1
        while k < len(spread_expr) and spread_expr[k] in " \t\n\r":
            k += 1
        if k >= len(spread_expr) or spread_expr[k] != "{":
            i = j + 1
            continue
        # Walk to matching `}`.
        bdepth = 0
        bstart = k
        while k < len(spread_expr):
            bch = spread_expr[k]
            if bch == "{":
                bdepth += 1
            elif bch == "}":
                bdepth -= 1
                if bdepth == 0:
                    break
            k += 1
        if k >= len(spread_expr):
            i = j + 1
            continue
        truthy = spread_expr[bstart + 1 : k]
        for km in re.finditer(
            r"(?:^|[\s,])([A-Za-z_$][\w$]*)\s*:", truthy
        ):
            keys.add(km.group(1))
        i = j + 1
    return keys


def extract_inline_conditional_keys(source: Path, const_name: str) -> set[str]:
    """Pull forwarded keys out of a `const NAME : T | null = COND ? { ... } : null;` pattern.

    Used by 5 of the 6 sub-builders in the controlParams composition
    inside `useSimStore.runSim` (threeLoopParams, pidParams, indiParams,
    smcParams, lmpcParams). Shape:

        const NAME: simApi.X | null =
          COND && extra
            ? {
                ...(Number.isFinite(src.foo) ? { foo: src.foo } : {}),
                ...(Number.isFinite(src.bar) ? { bar: src.bar } : {}),
              }
            : null;

    The extractor finds the const opener, walks forward past `=` to
    the first `?` at top-level depth (skipping strings, comments, and
    any brackets/braces/parens that may appear inside the condition),
    then locates the immediately-following `{` that opens the truthy-
    branch object literal, and walks to its matching `}`. The body
    is then scanned for spread-shorthand keys via the same Pattern B
    regex used by `extract_inline_iife_keys`.

    Honest scope (Rule #38): supports ONLY the
    `{ ...spread, ...spread }` shape (the canonical 5-sub-builder
    pattern). Inline dot-assignment in a ternary's truthy branch
    (e.g. `? (() => { acc.x = ...; return acc; })() : null`) would
    need a fourth extractor — out of scope until a sub-builder
    actually adopts that shape.
    """
    if not source.exists():
        return set()
    text = source.read_text(encoding="utf-8")
    # Opener: `const NAME[: type] = `
    opener = re.compile(
        rf"const\s+{re.escape(const_name)}\b[^=]*=",
    )
    m = opener.search(text)
    if not m:
        return set()
    # From the position immediately after `=`, walk forward to find the
    # first `?` at top-level (string/comment-aware, depth-aware: do not
    # match `?` inside any `(`/`[`/`{` group nor inside a string/comment).
    cursor = m.end()
    paren_depth = 0
    bracket_depth = 0
    brace_depth = 0
    in_string: str | None = None
    in_line_comment = False
    in_block_comment = False
    question_pos = -1
    while cursor < len(text):
        ch = text[cursor]
        nxt = text[cursor + 1] if cursor + 1 < len(text) else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            cursor += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                cursor += 2
                continue
            cursor += 1
            continue
        if in_string is not None:
            if ch == "\\":
                cursor += 2
                continue
            if ch == in_string:
                in_string = None
            cursor += 1
            continue
        if ch == "/" and nxt == "/":
            in_line_comment = True
            cursor += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            cursor += 2
            continue
        if ch in ("'", '"', "`"):
            in_string = ch
            cursor += 1
            continue
        if ch == "(":
            paren_depth += 1
        elif ch == ")":
            paren_depth -= 1
        elif ch == "[":
            bracket_depth += 1
        elif ch == "]":
            bracket_depth -= 1
        elif ch == "{":
            brace_depth += 1
        elif ch == "}":
            brace_depth -= 1
        elif (
            ch == "?"
            and paren_depth == 0
            and bracket_depth == 0
            and brace_depth == 0
            # Skip TS optional-chaining (`?.`) and nullish-coalescing (`??`).
            and nxt not in ("?", ".")
        ):
            question_pos = cursor
            break
        elif ch == ";" and paren_depth == 0 and bracket_depth == 0 and brace_depth == 0:
            # We crossed the end of the declaration without seeing `?` at
            # depth 0 → the const is NOT a ternary-with-object pattern.
            return set()
        cursor += 1
    if question_pos < 0:
        return set()
    # From the `?` position, find the next `{` at top-level (likewise
    # string/comment-aware). That brace opens the truthy-branch literal.
    cursor = question_pos + 1
    in_string = None
    in_line_comment = False
    in_block_comment = False
    brace_open_pos = -1
    while cursor < len(text):
        ch = text[cursor]
        nxt = text[cursor + 1] if cursor + 1 < len(text) else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            cursor += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                cursor += 2
                continue
            cursor += 1
            continue
        if in_string is not None:
            if ch == "\\":
                cursor += 2
                continue
            if ch == in_string:
                in_string = None
            cursor += 1
            continue
        if ch == "/" and nxt == "/":
            in_line_comment = True
            cursor += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            cursor += 2
            continue
        if ch in ("'", '"', "`"):
            in_string = ch
            cursor += 1
            continue
        if ch == "{":
            brace_open_pos = cursor
            break
        if not ch.isspace():
            # Anything else between `?` and `{` (e.g. parenthesised
            # expression `? (a + b) : c`) ⇒ NOT a ternary-with-object
            # literal — bail.
            if ch == "(" or ch.isalnum() or ch in "_$":
                return set()
        cursor += 1
    if brace_open_pos < 0:
        return set()
    # Walk to the matching `}` with the same string/comment/brace state.
    start = brace_open_pos
    cursor = start
    depth = 0
    in_string = None
    in_line_comment = False
    in_block_comment = False
    body_end = -1
    while cursor < len(text):
        ch = text[cursor]
        nxt = text[cursor + 1] if cursor + 1 < len(text) else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            cursor += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                cursor += 2
                continue
            cursor += 1
            continue
        if in_string is not None:
            if ch == "\\":
                cursor += 2
                continue
            if ch == in_string:
                in_string = None
            cursor += 1
            continue
        if ch == "/" and nxt == "/":
            in_line_comment = True
            cursor += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            cursor += 2
            continue
        if ch in ("'", '"', "`"):
            in_string = ch
            cursor += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                body_end = cursor
                break
        cursor += 1
    if body_end < 0:
        return set()
    body = text[start + 1 : body_end]
    # Pull keys from spread literals via the shared paren-balanced
    # helper (J-R7.RULE55.6 founding bug-fix — see
    # `_extract_spread_keys` docstring).
    keys: set[str] = _extract_spread_keys(body)
    # Also pick up DIRECT keys in the literal (e.g. `foo: src.foo`)
    # at depth-0 of the body. We approximate by scanning at depth 0
    # for `<ident>:` shortly after `{` or `,` separators. The
    # spread-walker above already harvests `...(cond ? { key: val } : {})`
    # bodies, so this pass is for the rare shape where the truthy
    # branch contains a direct key entry alongside spreads.
    depth = 0
    cursor = 0
    while cursor < len(body):
        ch = body[cursor]
        if ch == "{" or ch == "[" or ch == "(":
            depth += 1
            cursor += 1
            continue
        if ch == "}" or ch == "]" or ch == ")":
            depth -= 1
            cursor += 1
            continue
        if depth == 0 and ch == ",":
            cursor += 1
            while cursor < len(body) and body[cursor] in " \t\r\n":
                cursor += 1
            tok = re.match(r"([A-Za-z_$][\w$]*)\s*:", body[cursor:])
            if tok:
                keys.add(tok.group(1))
                cursor += tok.end()
                continue
        cursor += 1
    # Also catch the FIRST direct key right after the opening `{`.
    head = body.lstrip()
    if not head.startswith("..."):
        tok = re.match(r"([A-Za-z_$][\w$]*)\s*:", head)
        if tok:
            keys.add(tok.group(1))
    return keys


def extract_composition_sub_builders(source: Path, const_name: str) -> list[str]:
    """Parse `const NAME[: type] = A ?? B ?? C ?? D;` and return [A, B, C, D].

    The composition shape is the canonical store-method idiom used by
    `controlParams` in `useSimStore.runSim`: a chain of `??` operands
    where each operand is a bare identifier naming a previously-
    declared sub-builder. Whitespace, line breaks, and trailing
    comments are tolerated; anything more complex than a bare-
    identifier chain (function calls, expressions, ternaries) makes
    the extractor bail (return `[]`) — those shapes are out of scope.
    """
    if not source.exists():
        return []
    text = source.read_text(encoding="utf-8")
    # Find: `const NAME[: type] = <rhs>;`
    # The rhs goes from the `=` to the next top-level `;`.
    opener = re.compile(
        rf"const\s+{re.escape(const_name)}\b[^=]*=",
    )
    m = opener.search(text)
    if not m:
        return []
    cursor = m.end()
    # Walk to the next `;` at top-level depth (skipping strings, comments,
    # brackets, braces, parens — though a composition has none of these).
    paren_depth = 0
    bracket_depth = 0
    brace_depth = 0
    in_string: str | None = None
    in_line_comment = False
    in_block_comment = False
    rhs_start = cursor
    rhs_end = -1
    while cursor < len(text):
        ch = text[cursor]
        nxt = text[cursor + 1] if cursor + 1 < len(text) else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            cursor += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                cursor += 2
                continue
            cursor += 1
            continue
        if in_string is not None:
            if ch == "\\":
                cursor += 2
                continue
            if ch == in_string:
                in_string = None
            cursor += 1
            continue
        if ch == "/" and nxt == "/":
            in_line_comment = True
            cursor += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            cursor += 2
            continue
        if ch in ("'", '"', "`"):
            in_string = ch
            cursor += 1
            continue
        if ch == "(":
            paren_depth += 1
        elif ch == ")":
            paren_depth -= 1
        elif ch == "[":
            bracket_depth += 1
        elif ch == "]":
            bracket_depth -= 1
        elif ch == "{":
            brace_depth += 1
        elif ch == "}":
            brace_depth -= 1
        elif ch == ";" and paren_depth == 0 and bracket_depth == 0 and brace_depth == 0:
            rhs_end = cursor
            break
        cursor += 1
    if rhs_end < 0:
        return []
    rhs = text[rhs_start:rhs_end]
    # Strip line + block comments from the rhs (string-aware) so we can
    # split on `??` cleanly.
    def _strip(s: str) -> str:
        out: list[str] = []
        i = 0
        in_str: str | None = None
        while i < len(s):
            ch = s[i]
            nx = s[i + 1] if i + 1 < len(s) else ""
            if in_str is not None:
                if ch == "\\" and i + 1 < len(s):
                    out.append(ch)
                    out.append(s[i + 1])
                    i += 2
                    continue
                if ch == in_str:
                    in_str = None
                out.append(ch)
                i += 1
                continue
            if ch == "/" and nx == "/":
                while i < len(s) and s[i] != "\n":
                    i += 1
                continue
            if ch == "/" and nx == "*":
                i += 2
                while i + 1 < len(s) and not (s[i] == "*" and s[i + 1] == "/"):
                    i += 1
                if i + 1 < len(s):
                    i += 2
                continue
            if ch in ("'", '"', "`"):
                in_str = ch
            out.append(ch)
            i += 1
        return "".join(out)

    cleaned = _strip(rhs).strip()
    # Split on `??` and validate each operand is a bare identifier.
    parts = [p.strip() for p in cleaned.split("??")]
    builders: list[str] = []
    for p in parts:
        tok = re.match(r"^([A-Za-z_$][\w$]*)$", p)
        if not tok:
            builders = []
            break
        builders.append(tok.group(1))
    if len(builders) >= 2:
        return builders
    # J-AUDIT-GREEN (2026-07-04) — merge-ternary composition shape.
    # The `controlParams` composition was refactored (passthrough merge)
    # from a bare `A ?? B ?? C` chain to:
    #
    #   const controlParams: T | null =
    #     A || B
    #       ? { ...(A ?? {}), ...(B ?? {}) }
    #       : null;
    #
    # which the bare-chain parser above rejects — the pre-fix gate then
    # read 0 keys and reported EVERY interface field as a fresh Rule #55
    # violation (80 false errors). The merge-ternary sub-builders are the
    # spread operands inside the object literal: `...(IDENT ?? {})` or
    # `...IDENT`. Each operand may itself be a nested composition const
    # (e.g. `structuredControlParams = threeLoop ?? pid ?? ...`) which
    # `extract_composition_keys` resolves recursively.
    ternary = re.match(
        r"^(?P<cond>[^?]+)\?\s*\{(?P<body>.*)\}\s*:\s*null$",
        cleaned,
        re.DOTALL,
    )
    if not ternary:
        return []
    # The condition must be identifiers joined by `||` (truthiness
    # selection over the same operands) — anything else is out of scope.
    cond_parts = [c.strip() for c in ternary.group("cond").split("||")]
    if not all(re.match(r"^[A-Za-z_$][\w$]*$", c) for c in cond_parts):
        return []
    spread_idents = re.findall(
        r"\.\.\.\(?\s*([A-Za-z_$][\w$]*)\s*(?:\?\?\s*\{\s*\}\s*)?\)?",
        ternary.group("body"),
    )
    if len(spread_idents) < 2:
        return []
    return spread_idents


def extract_composition_keys(
    source: Path, const_name: str, _visited: frozenset[str] = frozenset()
) -> set[str]:
    """Walk a `const NAME = A ?? B ?? C;` composition and union sub-builder keys.

    Each sub-builder is expected to be a previously-declared const that
    itself forwards keys onto the SAME interface (mutually exclusive at
    runtime — exactly one operand is non-null per request). We try the
    inline-IIFE extractor first (works for `(() => { acc.x = ...; })()`
    sub-builders like `lqrParams`); fall back to the inline-conditional
    extractor (works for `cond ? { ...spreads... } : null` sub-builders
    like the other 5 controlParams operands); finally recurse into a
    NESTED composition (works for the merge-ternary shape where one
    operand — e.g. `structuredControlParams` — is itself a `??` chain
    over the per-backend sub-builders; J-AUDIT-GREEN 2026-07-04). The
    `_visited` guard breaks reference cycles.

    The union semantics is correct under Rule #55 BECAUSE the composition
    is mutually exclusive: the only way for the operator to set, e.g.,
    `lqr_q_diag` is via `lqrParams`; if `lqrParams` forgets that key,
    no other sub-builder will set it. So missing-field detection on
    the union catches every silent drop, exactly like the per-builder
    contract does for single helpers.
    """
    if const_name in _visited:
        return set()
    sub_builders = extract_composition_sub_builders(source, const_name)
    if not sub_builders:
        return set()
    visited = _visited | {const_name}
    keys: set[str] = set()
    for sub in sub_builders:
        sub_keys = extract_inline_iife_keys(source, sub)
        if not sub_keys:
            sub_keys = extract_inline_conditional_keys(source, sub)
        if not sub_keys:
            sub_keys = extract_composition_keys(source, sub, visited)
        keys |= sub_keys
    return keys


def _match_brace(text: str, open_idx: int) -> int:
    """Return the index of the `}` matching the `{` at ``open_idx``.

    String/comment-aware (skips braces inside '...', "...", `...`,
    ``// ...`` line comments and ``/* ... */`` block comments). Returns
    -1 if no match is found. Shared by the ``vue_function`` extractor for
    both the function-body and the initial-literal brace walks.
    """
    depth = 0
    cursor = open_idx
    in_string: str | None = None
    in_line_comment = False
    in_block_comment = False
    while cursor < len(text):
        ch = text[cursor]
        nxt = text[cursor + 1] if cursor + 1 < len(text) else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            cursor += 1
            continue
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                cursor += 2
                continue
            cursor += 1
            continue
        if in_string is not None:
            if ch == "\\":
                cursor += 2
                continue
            if ch == in_string:
                in_string = None
            cursor += 1
            continue
        if ch == "/" and nxt == "/":
            in_line_comment = True
            cursor += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            cursor += 2
            continue
        if ch in ("'", '"', "`"):
            in_string = ch
            cursor += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return cursor
        cursor += 1
    return -1


def _strip_ts_block_and_line_comments(s: str) -> str:
    """Blank ``//`` + ``/* */`` comments (string-aware).

    Used by the ``vue_function`` extractor so a commented-out assignment
    (``// req.foo = ...``) is NOT counted as a forwarded key — the same
    F55 hazard the ``inline_iife`` extractor guards against (operator
    comments out a forward for debugging + forgets to restore it).
    """
    out: list[str] = []
    i = 0
    in_str: str | None = None
    while i < len(s):
        ch = s[i]
        nxt = s[i + 1] if i + 1 < len(s) else ""
        if in_str is not None:
            if ch == "\\":
                out.append(ch)
                if i + 1 < len(s):
                    out.append(s[i + 1])
                i += 2
                continue
            if ch == in_str:
                in_str = None
            out.append(ch)
            i += 1
            continue
        if ch == "/" and nxt == "/":
            while i < len(s) and s[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch == "/" and nxt == "*":
            while i + 1 < len(s) and not (s[i] == "*" and s[i + 1] == "/"):
                out.append("\n" if s[i] == "\n" else " ")
                i += 1
            if i + 1 < len(s):
                out.append("  ")
                i += 2
            continue
        if ch in ("'", '"', "`"):
            in_str = ch
        out.append(ch)
        i += 1
    return "".join(out)


def extract_vue_function_keys(source: Path, fn_name: str) -> set[str]:
    """Pull forwarded keys out of a Vue ``<script setup>`` builder function.

    Founding instance (J-GNC-LIVELAB-WIRE-GUARD, 2026-06-29): the
    ``buildCurrentRequest`` builder in ``GncFlowView.vue`` — the largest
    (~1086-line) + most-patched wire helper in the project, historically
    the source of the J-GNC-LIVELAB-PARITY silent drops (perAxisGains,
    gainScheduleEnabled, accel-path gains, success criteria, faults,
    scheduler rates) that were only ever caught when an operator noticed a
    knob had ZERO effect on the cyan curve. Shape::

        function buildCurrentRequest(): simApi.RunRequest {
          const req: simApi.RunRequest = { stop_on_ground_impact: true };
          if (ctx.vehicle_id != null) req.vehicle_id = ctx.vehicle_id;
          req.enable_high_mach_corrections = ctx.enable_high_mach_corrections;
          ...
          return req;
        }

    Neither the ``function`` extractor (expects ``export function`` +
    ``return { ... }`` literal) nor the ``inline_iife`` extractor (expects
    ``const NAME = (() => {...})()``) reads this shape: it is a plain
    (non-exported) function that builds a mutable accumulator from an
    initial object literal + ``acc.<key> = ...`` assignments and returns
    the variable. This extractor:

      1. Finds the function body via ``function NAME(...) {`` + a
         brace-balanced (string/comment-aware) walk (``_match_brace``).
      2. Detects the accumulator name from the trailing ``return <name>;``.
      3. Harvests keys from BOTH (a) the initial ``const <acc> ... = { ... }``
         object literal (depth-0 keys) AND (b) every ``<acc>.<key> = ...``
         assignment SCOPED to that exact accumulator — so nested
         ``params.x`` / ``gp.x`` mutations on OTHER local objects are NOT
         counted (strictly more precise than the permissive ``inline_iife``
         Pattern A, which counts any ``<ident>.<key> =``).

    Honest scope (Rule #38): regex + brace-walk, scoped to the returned
    accumulator. Assumes a single returned accumulator built by initial
    literal + dot-assignment (the canonical builder shape). A builder that
    returns a spread/merge (``return { ...a, ...b }``) or mutates via
    ``Object.assign(acc, ...)`` would need an extension + a new
    ``helper_kind`` — registering such a shape without the matching
    extractor is a noisy advisory failure (the gate reports the whole
    interface as missing), which is the right fail-loud direction.
    """
    if not source.exists():
        return set()
    text = source.read_text(encoding="utf-8")
    opener = re.compile(
        rf"(?:export\s+)?function\s+{re.escape(fn_name)}\b[^{{]*\{{",
    )
    m = opener.search(text)
    if not m:
        return set()
    body_open = m.end() - 1
    body_close = _match_brace(text, body_open)
    if body_close < 0:
        return set()
    body = _strip_ts_block_and_line_comments(text[body_open + 1 : body_close])
    # Accumulator = the identifier in the LAST `return <ident>;` (the
    # canonical builder returns its accumulator as the final statement;
    # nested-helper returns like `return out;` are earlier in the body).
    acc: str | None = None
    for rm in re.finditer(r"\breturn\s+([A-Za-z_$][\w$]*)\s*;", body):
        acc = rm.group(1)
    if acc is None:
        return set()
    keys: set[str] = set()
    # (a) initial literal: `const <acc> ... = { ... }` → depth-0 keys.
    lit_open = re.compile(rf"const\s+{re.escape(acc)}\b[^=]*=\s*\{{")
    lm = lit_open.search(body)
    if lm:
        lit_brace = lm.end() - 1
        lit_close = _match_brace(body, lit_brace)
        if lit_close > lit_brace:
            literal = body[lit_brace + 1 : lit_close]
            depth = 0
            cursor = 0
            while cursor < len(literal):
                ch = literal[cursor]
                if ch in "{[(":
                    depth += 1
                    cursor += 1
                    continue
                if ch in "}])":
                    depth -= 1
                    cursor += 1
                    continue
                if depth == 0:
                    tok = re.match(
                        r"\s*([A-Za-z_$][\w$]*)\s*:", literal[cursor:]
                    )
                    if tok:
                        keys.add(tok.group(1))
                        cursor += tok.end()
                        continue
                cursor += 1
    # (b) `<acc>.<key> =` assignments scoped to the accumulator (compound
    # assign tolerated; `==`/`===`/`!=` comparisons excluded via `(?!=)`).
    assign_pat = re.compile(
        rf"(?<![\w.]){re.escape(acc)}\.([A-Za-z_$][\w$]*)\s*"
        r"(?:\+|-|\*|/|%|\?\?|\|\||&&)?=(?!=)",
    )
    for am in assign_pat.finditer(body):
        keys.add(am.group(1))
    return keys


def load_registry() -> dict:
    if not REGISTRY.exists():
        return {"schema_version": 1, "entries": []}
    with REGISTRY.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--report", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not (args.report or args.check or args.json):
        args.report = True

    registry = load_registry()
    entries = registry.get("entries") or []

    report = {
        "schema_version": 1,
        "total_helpers": len(entries),
        "helpers": [],
        "validation_errors": [],
    }

    for entry in entries:
        helper_path = entry.get("helper_path", "")
        interface_name = entry.get("source_interface", "")
        helper_kind = entry.get("helper_kind", "function")
        # ── J-R7.RULE55.2 — optional override for the file declaring the
        # source interface. Inline IIFEs typically forward a wire shape
        # whose `export interface` lives in a sibling api/* module rather
        # than the store file the IIFE is embedded in. When unset, fall
        # back to the helper file (the founding `function` shape, where
        # the interface + helper share a module). ──────────────────────
        interface_source_file = entry.get("interface_source_file", "")
        if not helper_path or not interface_name:
            report["validation_errors"].append(
                "entry has empty helper_path or source_interface"
            )
            continue
        if helper_kind not in (
            "function",
            "inline_iife",
            "composition",
            "vue_function",
        ):
            report["validation_errors"].append(
                f"{helper_path}: unknown helper_kind '{helper_kind}' — must be "
                f"'function', 'inline_iife', 'composition', or 'vue_function'"
            )
            continue
        file_path, _, fn_name = helper_path.partition("::")
        source = REPO_ROOT / file_path
        interface_source = (
            REPO_ROOT / interface_source_file if interface_source_file else source
        )
        interface_fields = extract_ts_interface_fields(
            interface_source, interface_name
        )
        if helper_kind == "inline_iife":
            helper_keys = extract_inline_iife_keys(source, fn_name)
        elif helper_kind == "composition":
            helper_keys = extract_composition_keys(source, fn_name)
        elif helper_kind == "vue_function":
            helper_keys = extract_vue_function_keys(source, fn_name)
        else:
            helper_keys = extract_helper_keys(source, fn_name)
        missing = interface_fields - helper_keys
        declared_missing = {m.get("field") for m in (entry.get("missing_fields") or [])}
        fresh_missing = sorted(missing - declared_missing)
        helper_summary = {
            "helper": helper_path,
            "helper_kind": helper_kind,
            "interface_fields": len(interface_fields),
            "helper_keys": len(helper_keys),
            "missing_total": len(missing),
            "missing_declared": sorted(declared_missing),
            "missing_fresh": fresh_missing,
        }
        report["helpers"].append(helper_summary)
        for fld in fresh_missing:
            report["validation_errors"].append(
                f"{helper_path} ({helper_kind}): interface field `{fld}` "
                f"is not forwarded + not declared in "
                f"WIRE_HELPER_REGISTRY.yaml::missing_fields"
            )

    if args.json:
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
        return 0

    sys.stdout.write(
        f"Rule #55 — Wire-Helper Field Completeness gate\n"
        f"  Total helpers:        {len(entries)}\n"
        f"  Validation errors:    {len(report['validation_errors'])}\n"
    )
    for h in report["helpers"]:
        sys.stdout.write(
            f"  {h['helper']}  [{h.get('helper_kind', 'function')}]\n"
            f"    interface_fields={h['interface_fields']} "
            f"helper_keys={h['helper_keys']} "
            f"missing={h['missing_total']} "
            f"(declared={len(h['missing_declared'])}, "
            f"fresh={len(h['missing_fresh'])})\n"
        )
        if h["missing_fresh"]:
            sys.stdout.write(f"    Fresh: {', '.join(h['missing_fresh'])}\n")
    if report["validation_errors"]:
        sys.stdout.write("\nErrors:\n")
        for err in report["validation_errors"]:
            sys.stdout.write(f"  - {err}\n")

    if args.check and report["validation_errors"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
