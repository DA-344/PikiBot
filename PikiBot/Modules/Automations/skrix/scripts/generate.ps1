$ErrorActionPreference = "Stop"

.\.venv\Scripts\Activate.ps1

$Root    = Split-Path -Parent $PSScriptRoot          # ...\skrix
$Grammar = Join-Path $Root "grammar"
$Out     = Join-Path $Root "parser\generated"

New-Item -ItemType Directory -Force $Out | Out-Null
New-Item -ItemType File -Force (Join-Path $Out "__init__.py") | Out-Null

Write-Host "== grammar lint"
python (Join-Path $PSScriptRoot "lint_grammar.py") (Join-Path $Grammar "Skrix.g4")
if ($LASTEXITCODE -ne 0) { throw "linting failed" }

Write-Host "== generating parser with antlr"
$antlrArgs = @("-Dlanguage=Python3", "-visitor", "-no-listener", "-Werror",
               "-encoding", "UTF-8", "-o", $Out, "Skrix.g4")
Push-Location $Grammar
try {
    if ($env:ANTLR_JAR) { java -jar $env:ANTLR_JAR @antlrArgs }
    else                { antlr4 @antlrArgs }
    if ($LASTEXITCODE -ne 0) {
        throw ("ANTLR terminated with error exit code $LASTEXITCODE")
    }
} finally { Pop-Location }

Write-Host "OK: parser generated in $Out"
