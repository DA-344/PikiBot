"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# The texts of the module, in the language of the server that is being answered. It is not named ``_``
# because that is the name of the values that are not used. Run ``make i18n-extract`` after changing a text.
from __future__ import annotations

from PikiBot.API import N_, Texts

from .enums import LedgerEntryKind

__all__ = ("LEDGER_KINDS", "N_", "tr", "tr_value")

tr = Texts(__name__)

LEDGER_KINDS = {
    LedgerEntryKind.MINT: N_("Money issued"),
    LedgerEntryKind.BURN: N_("Money withdrawn from circulation"),
    LedgerEntryKind.DEPOSIT: N_("Deposit"),
    LedgerEntryKind.DIVIDEND: N_("Dividend"),
    LedgerEntryKind.FEE: N_("Fee"),
    LedgerEntryKind.FREIGHT: N_("Transport"),
    LedgerEntryKind.INTEREST: N_("Interest"),
    LedgerEntryKind.LOAN_DISBURSEMENT: N_("Loan received"),
    LedgerEntryKind.LOAN_INSTALLMENT: N_("Loan payment"),
    LedgerEntryKind.LOAN_RECOVERY: N_("Loan recovery"),
    LedgerEntryKind.LOAN_REPAYMENT: N_("Early loan payment"),
    LedgerEntryKind.PERIOD_CLOSE: N_("End of the day"),
    LedgerEntryKind.SALE: N_("Sale"),
    LedgerEntryKind.SUBSIDY: N_("Subsidy"),
    LedgerEntryKind.TARIFF: N_("Tariff"),
    LedgerEntryKind.TAX: N_("Tax"),
    LedgerEntryKind.TRANSFER: N_("Transfer"),
    LedgerEntryKind.WAGE: N_("Wage"),
    LedgerEntryKind.WITHDRAWAL: N_("Withdrawal"),
    LedgerEntryKind.FX_IN: N_("Currency exchange"),
}

# The values of ``enums.py`` that users see, which are translated with :func:`tr_value`.
_LABELS = (
    # company types
    N_("Private"),
    N_("Public"),
    N_("Cooperative"),
    # government types
    N_("Appointed"),
    N_("Elected"),
    # states
    N_("Passed"),
    N_("Rejected"),
    N_("Void"),
    N_("Active"),
    N_("Repaid"),
    N_("Defaulted"),
    N_("Building"),
    N_("Done"),
    # effects of the policies
    N_("Tax"),
    N_("Tariff"),
    N_("Subsidy"),
    N_("Prohibit"),
    N_("Limit"),
    N_("Exempt"),
)


# "Open" is also the label of a button, which is a different word in other languages.
_STATES = {"open": N_("Voting open")}

# What the module writes in the transactions. They are stored in English, and translated when shown.
_MEMOS = (
    N_("company creation fee"),
    N_("issuance"),
    N_("listing fee"),
    N_("logistics cost"),
    N_("public funding"),
    N_("starting treasury funds"),
    N_("wage"),
)


def tr_value(value: str) -> str:
    """The name of a value of an enum."""
    return tr(_STATES.get(value) or value.replace("_", " ").capitalize())
