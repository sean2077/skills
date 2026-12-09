# Line Endings (`.gitattributes` & `.editorconfig`)

## What `agent-scaffold` manages

- **`.gitattributes` managed block** (`# agent-scaffold:line-endings:start` ... `# agent-scaffold:line-endings:end`) is prepended at the top:
  ```gitattributes
  * text=auto eol=lf
  *.[bB][aA][tT] text eol=crlf
  *.[cC][mM][dD] text eol=crlf
  ```
  Plus managed `eol=lf` lines for `.agents/tools/*.py` (and `.agents/conventions/*.md`, `.agents/tools/release/*` when enabled).
- **Precedence**: Git applies the **last** matching rule in `.gitattributes` and nested `.gitattributes` files win over root rules — so project exceptions below the managed block are always preserved.
- **`.editorconfig`**: seeded only when missing; project-owned thereafter. Align editor EOL overrides with any `.gitattributes` exceptions.
- **No implicit renormalization**: installation never runs `git add --renormalize` or rewrites working-tree files.

## Exact-byte fixtures & exceptions

- Use **`-text`** (or `binary`) for files whose exact byte sequences must never be converted (binary formats, golden fixtures asserting exact CRLF/LF bytes).
- Use **`text eol=crlf`** for Windows-only text formats that must check out with CRLF (`.bat`, `.cmd`, `.ps1` if required by project policy).

## Authorized EOL migration

When `verify` reports `eol.tracked-crlf` (tracked files stored with CRLF in the Git index under an `eol=lf` rule):

1. Inspect affected files first:
   ```bash
   git -C "$repo" ls-files --eol | grep 'i/crlf'
   ```
2. Add `-text` or `text eol=crlf` exceptions below the managed block for any files that genuinely require CRLF or raw bytes.
3. With explicit user authorization on a clean working tree, normalize the index in a dedicated commit:
   ```bash
   git -C "$repo" add --renormalize .
   git -C "$repo" status --short
   git -C "$repo" commit -m "chore: normalize line endings per .gitattributes"
   ```
   (`git add --renormalize .` updates the index without rewriting untouched working-tree files; run `git checkout -- .` only on a clean tree when you also want working files refreshed.)
