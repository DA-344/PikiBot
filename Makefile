PYTHON := python
.PHONY: help i18n-compile i18n-extract

## Usage: help
## Show available commands and their usage.
help:
	$(PYTHON) scripts/help.py


## Usage: i18n-compile LOCALE_DIR=<path> DOMAINS=<domain1>,<domain2>,...
## Compiles all translations catalogs and domains in the specified LOCALE_DIR. This is optional, as the bot can read
## the .po files, but it starts faster. DOMAINS is optional and may be specified as a
## comma-separated list of domains to compile.
i18n-compile:
	$(PYTHON) scripts/i18n/compile.py \
		--locale-dir "$(LOCALE_DIR)" \
		--domains "$(DOMAINS)"


## Usage: i18n-extract EXTENSION=<path> LOCALES=<language1>,<language2>,...
## Updates the translations of a module or plugin with the texts of its commands and of its code, and keeps the ones
## that are already translated. LOCALES is only needed to add new languages. EXTENSION=PikiBot/Core is for the help command
## and the other texts of the bot itself.
i18n-extract:
	$(PYTHON) scripts/i18n/extract.py \
		--extension "$(EXTENSION)" \
		--locales "$(LOCALES)"
