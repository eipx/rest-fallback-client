"""
Error handling for the agent transport clients.
"""
from typing import Any, Optional


class AgentError(Exception):
    """Common base for both transports' errors, so callers that must survive
    a host switching transports can catch one ancestor."""
    pass


class RESTError(AgentError):
    """Base exception for all REST-related errors."""

    def __init__(
        self,
        message: str,
        **kwargs: Any
    ) -> None:
        """Initialize the REST error.

        Args:
            message: Human-readable error message
            **kwargs: Additional error context
        """
        self.additional_info = kwargs
        super().__init__(message)

    def __str__(self) -> str:
        """Return a string representation of the error."""
        parts = [f"REST Error: {super().__str__()}"]
        if self.additional_info:
            parts.append("Additional Info: " +
                       ", ".join(f"{k}={v}" for k, v in self.additional_info.items()))
        return "\n".join(parts)


class RESTConnectionError(RESTError):
    """Raised when a connection to the REST service fails."""

    def __init__(self, url: str, error: Optional[Exception] = None) -> None:
        """Initialize connection error.

        Args:
            url: The URL that failed to connect
            error: The underlying exception if available
        """
        message = f"Failed to connect to REST service at {url}"
        if error:
            message += f": {str(error)}"
        super().__init__(message, error_type="connection")


class RESTTimeoutError(RESTError):
    """Raised when a REST request times out."""

    def __init__(self, timeout: int, operation: str) -> None:
        """Initialize timeout error.

        Args:
            timeout: The timeout value in seconds
            operation: The REST operation that timed out
        """
        message = f"REST request to {operation} timed out after {timeout} seconds"
        super().__init__(message, error_type="timeout", timeout=timeout, operation=operation)


class RESTResponseError(RESTError):
    """Raised when the REST service returns an error or invalid response."""

    def __init__(self, status_code: Optional[int], message: str, url: str) -> None:
        """Initialize response error.

        Args:
            status_code: The HTTP status code, or None for an invalid response
            message: The error message reported by the service
            url: The URL of the failed request
        """
        self.status_code = status_code
        if status_code is not None:
            full_message = f"REST service at {url} returned {status_code}: {message}"
        else:
            full_message = f"REST service at {url} returned an invalid response: {message}"
        super().__init__(full_message, error_type="response", status_code=status_code)


class SOAPError(AgentError):
    """Base exception for legacy SOAP transport errors (implementation elided)."""
    pass


class SOAPConnectionError(SOAPError):
    """Raised when a connection to the legacy SOAP service fails."""
    pass
