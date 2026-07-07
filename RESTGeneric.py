"""
Generic REST Client.

This module provides a generic REST client implementation for the remote
execution agent's REST API (available on newer agent versions with the REST
module enabled), using the requests library. It is the REST counterpart of
the legacy SOAP transport.
"""

from typing import Any, Dict, Optional
import os
import requests

from errors import (
    RESTError,
    RESTConnectionError,
    RESTTimeoutError,
    RESTResponseError,
)


def _timeout_from_env(default: int = 300) -> int:
    """Read the default timeout from REST_TIMEOUT/SOAP_TIMEOUT.

    Malformed values fall back to the default instead of failing at import
    time, which would take down every importer regardless of transport.

    Args:
        default: Timeout in seconds when no usable value is set

    Returns:
        The timeout in seconds
    """
    value = os.getenv("REST_TIMEOUT", os.getenv("SOAP_TIMEOUT"))
    try:
        parsed = int(value) if value else default
    except ValueError:
        return default
    return parsed if parsed > 0 else default


class RESTGeneric:
    """
    Generic REST client for the agent REST API.

    This class provides a thin JSON-over-HTTP interface for interacting with
    the agent's REST endpoints with consistent error handling, using the
    requests library. Endpoints are addressed relative to the /agent context,
    which the agent serves on the same port as its SOAP interfaces.
    """
    # Default settings
    DEFAULT_TIMEOUT = _timeout_from_env()
    DEFAULT_PORT = 8080
    # Cap on the TCP connect phase so that unreachable hosts fail fast rather
    # than consuming the whole request timeout before SOAP fallback can run
    CONNECT_TIMEOUT = 10

    def __init__(
        self,
        host: str,
        timeout: int = DEFAULT_TIMEOUT,
        port: int = DEFAULT_PORT,
        **kwargs: Any
    ) -> None:
        """
        Initialize the REST client.

        Args:
            host: host name
            timeout: Request timeout in seconds
            port: Port on which the agent serves its REST API
            **kwargs: Additional arguments, accepted for compatibility with
                callers that forward their own keyword arguments
        """
        self._host = host
        self.set_timeout(timeout)
        self.base_url = f"http://{host}:{port}/agent"
        # one connection per client, reused across the polling loops; a
        # throwaway connection per call makes every transient blip fatal
        self._http = requests.Session()

    def set_timeout(self, timeout: int) -> None:
        """Set the request timeout.

        Args:
            timeout: Timeout in seconds

        Raises:
            ValueError: If the timeout is not a positive number, which would
                otherwise surface as an opaque error deep inside a request
                (or, for None, as no timeout at all)
        """
        if not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ValueError(f"timeout must be a positive number of seconds, got {timeout!r}")
        self.timeout = timeout

    def __reduce__(self):
        # a client holds a live connection and its session dies with the
        # object; a copy sharing that state would force-kill the original's
        # processes when the copy is garbage collected
        raise TypeError(f"{type(self).__name__} holds a live agent session and cannot be copied or pickled")

    def call_endpoint(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        params: Optional[Dict[str, str]] = None,
        timeout: Optional[int] = None
    ) -> Any:
        """Call a REST endpoint with the given parameters.

        Args:
            method: HTTP method (GET, POST, DELETE, ...)
            path: Endpoint path relative to the /agent context (e.g. "/sessions")
            body: Optional JSON request body
            params: Optional query parameters
            timeout: Optional read timeout in seconds overriding the client default

        Returns:
            The parsed JSON response as a dict, or None for empty responses

        Raises:
            RESTConnectionError: If the service cannot be reached
            RESTTimeoutError: If the request times out
            RESTResponseError: If the service returns an error or invalid response
        """
        url = f"{self.base_url}{path}"
        read_timeout = self.timeout if timeout is None else timeout
        try:
            response = self._http.request(
                method,
                url,
                json=body,
                params=params,
                timeout=(min(self.CONNECT_TIMEOUT, read_timeout), read_timeout)
            )
        except requests.ConnectTimeout as e:
            # ConnectTimeout inherits from both ConnectionError and Timeout;
            # classify it as a connectivity failure so that callers probing
            # for REST support can fall back to SOAP
            raise RESTConnectionError(url, e) from e
        except requests.Timeout as e:
            raise RESTTimeoutError(read_timeout, f"{method} {path}") from e
        except requests.ConnectionError as e:
            raise RESTConnectionError(url, e) from e
        except requests.RequestException as e:
            raise RESTError(
                f"HTTP error calling REST endpoint '{method} {path}': {str(e)}"
            ) from e
        if not response.ok:
            raise RESTResponseError(response.status_code,
                                    self._error_message(response),
                                    url)
        if response.status_code == 204 or not response.content:
            return None
        try:
            return response.json()
        except ValueError as e:
            raise RESTResponseError(None,
                                    f"expected JSON, got: {self._body_snippet(response)}",
                                    url) from e

    @staticmethod
    def _error_message(response: requests.Response) -> str:
        """Extract the error message from an error response.

        Args:
            response: The requests Response object

        Returns:
            The "error" field of a JSON error body, or a plain-text snippet
            for non-JSON bodies (e.g. agent versions without the REST module
            answer with an HTML error page)
        """
        try:
            return response.json()["error"]
        except (ValueError, KeyError, TypeError):
            return RESTGeneric._body_snippet(response)

    @staticmethod
    def _body_snippet(response: requests.Response) -> str:
        """Return a short single-line snippet of a response body.

        Args:
            response: The requests Response object

        Returns:
            The whitespace-collapsed body truncated to 200 characters, or the
            HTTP reason phrase when the body is empty
        """
        return " ".join(response.text.split())[:200] or response.reason
