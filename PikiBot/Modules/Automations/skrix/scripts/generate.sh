set -euo pipefail
cd "$(dirname "$0")/.."

OUT=./PikiBot/Modules/Automations/skrix/parser/generated

mkdir -p "$OUT" && touch "$OUT/__init__.py"

if [[ -n "${ANTLR_JAR:-}" ]];
then ANTLR=(java -jar "$ANTLR_JAR");
else ANTLR=(antlr4);
fi

uv run ./PikiBot/Modules/Automations/skrix/scripts/lint_grammar.py

(
    cd ./PikiBot/Modules/Automations/skrix/grammar && "${ANTLR[@]}" -Dlanguage=Python3 -visitor -no-listener -Werror \
    -o "$OUT" Skrix.g4
)

echo "OK: parser generated at $OUT"

