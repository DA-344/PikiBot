import re
import sys
from pathlib import Path

skrix_root = Path(__file__).resolve().parent.parent

src = Path(
    sys.argv[1] if len(sys.argv) > 1 else skrix_root / "grammar" / "Skrix.g4"
).read_text()
errors = []

clean = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
clean = re.sub(r"//[^\n]*", "", clean)
body = re.sub(
    r"'(?:\\.|[^'\\])*'|\[(?:\\.|[^\]\\])*\]",
    (lambda m: "'" if m.group()[0] == "'" else "[]"),
    clean,
)

m_g, m_t = (
    re.search(r"^grammar\s+Skrix\s*;", body, re.M),
    re.search(r"^tokens\s*\{", body, re.M),
)
first_rule = re.search(r"^(?:fragment\s+)?[A-Za-z_]\w*\s*:", body, re.M)
if not m_g:
    errors.append("missing `grammar Skrix;`")
if not m_t:
    errors.append("missing tokens{}")
elif first_rule and m_t.start() > first_rule.start():
    errors.append("tokens{} after rules")

rules = {}
for m in re.finditer(
    r"^(fragment\s+)?([A-Za-z_]\w*)\s*:(.*?);\s*(?=^(?:fragment\s+)?[A-Za-z_]\w*\s*:|\Z)",
    body,
    re.M | re.S,
):
    rules[m.group(2)] = (bool(m.group(1)), m.group(3))
parser_rules = {n for n in rules if n[0].islower()}
lexer_rules = {n for n in rules if n[0].isupper()}
declared_tokens = set(
    re.findall(
        r"\b([A-Z][A-Z_]*)\b",
        re.search(r"tokens\s*\{(.*?)}", body, re.S).group(1),  # ty: ignore[missing-union-attribute]
    )
)
known = lexer_rules | declared_tokens | {"EOF"}

for n in parser_rules:
    text = re.sub(r"<[^>]*>", "", re.sub(r"#\s*\w+", "", rules[n][1]))
    for t in set(re.findall(r"\b[A-Z][A-Z0-9_]*\b", text)):
        if t not in known:
            errors.append(f"rule {n}: undefined token {t}")
    for r in set(re.findall(r"\b[a-z]\w*\b", re.sub(r"\b\w+=", "", text))):
        if r not in parser_rules and r != "assoc":
            errors.append(f"rule {n}: non-existing rule reference {r}")
for n in lexer_rules:
    for r in set(re.findall(r"\b[A-Z][A-Z0-9_]*\b", rules[n][1])):
        if r not in lexer_rules:
            errors.append(f"lexer {n}: reference to {r} not found")

kw_tokens = {
    n for n in lexer_rules if re.fullmatch(r"\s*''\s*", rules[n][1].strip()) is not None
}
kw_tokens = {
    m.group(1) for m in re.finditer(r"^([A-Z]+)\s*:\s*'[a-z]+'\s*;", clean, re.M)
}
in_keyword = set(re.findall(r"\b[A-Z]+\b", rules["keyword"][1]))
if kw_tokens != in_keyword:
    errors.append(
        f"keyword unsynced: missing {sorted(kw_tokens - in_keyword)}, left over {sorted(in_keyword - kw_tokens)}"
    )
soft = set(re.findall(r"\b[A-Z]+\b", rules["softKeyword"][1]))
if not soft <= kw_tokens:
    errors.append("softKeyword contains tokens which are not keywords")

if re.search(
    r"\bWHILE\b", "".join(rules[n][1] for n in parser_rules if n != "keyword")
):
    errors.append("WHILE used in a parser rule")
if "commandDeclaration" in rules:
    errors.append("commandDeclaration not yet implemented")

for n, (_, b) in rules.items():
    for o, c in ("()", "[]"):
        if b.count(o) != b.count(c):
            errors.append(f"rule {n}: {o}{c} unbalanced")


print(
    f"rules parser: {len(parser_rules)}, lexer: {len(lexer_rules)}, keywords: {len(kw_tokens)}"
)
print("\n".join("ERROR: " + e for e in errors) or "lint OK")
sys.exit(1 if errors else 0)
