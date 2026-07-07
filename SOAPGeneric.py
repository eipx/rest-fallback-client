"""
Interface stub for the legacy SOAP transport.

The real implementation (a hand-rolled SOAP-over-HTTP client) predates the
REST migration and is not part of this snapshot. Only the surface that the
REST-preferred facade relies on is declared here.
"""

from typing import Any


class SOAPGeneric:
    """Legacy SOAP client base (implementation elided)."""

    SOAP_JAX_WS = "JAX-WS"

    def __init__(
        self,
        host: str,
        interface: str,
        session,
        service_type: str = SOAP_JAX_WS,
        namespace: str = None,
        **kwargs: Any
    ) -> None:
        raise NotImplementedError("legacy SOAP transport elided from this snapshot")

    def call_method(self, method_name: str, **params: Any) -> Any:
        """POSTs a SOAP envelope for method_name and returns the parsed
        response body as a flat dict (JAX-WS responses expose the payload
        under the "return" key)."""
        raise NotImplementedError

    def set_timeout(self, timeout: int) -> None:
        raise NotImplementedError
