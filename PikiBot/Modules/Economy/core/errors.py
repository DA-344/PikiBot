from typing import Sequence

class EconomyError(Exception):
    """Business rule error. Its message is suitable for showing to the user."""
    
class NotFound(EconomyError):
    """The requested entity does not exist."""
    
class PermissionDenied(EconomyError):
    """The actor does not have competence for the action."""
    
class InvalidInput(EconomyError):
    """Invalid input data."""
    
class InsufficientFunds(EconomyError):
    """The source account does not have sufficient funds."""
    
class InsufficientStock(EconomyError):
    """Not enough stock available."""
    
class DuplicateOperation(EconomyError):
    """The operation has already been processed (idempotency key repeated)."""
    
class PolicyDenied(EconomyError):
    """A valid policy is preventing the operation."""
    
class PolicyValidationError(EconomyError):
    """The policy definition is invalid."""
    
    def __init__(self, errors: Sequence[str]) -> None:
        self.errors: list[str] = list(errors)
        super().__init__("Invalid policy:\n" + "\n".join(f"- {e}" for e in self.errors))
