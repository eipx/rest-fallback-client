"""
Client for the remote agent's process interface.

Prefers the agent's REST API (available on newer agent versions with the
REST module enabled) and transparently falls back to the legacy SOAP endpoint
when the target host's agent predates the REST module, so that hosts which
have not taken the newest agent keep working unchanged.

The AGENT_TRANSPORT environment variable forces a transport:
    auto - probe for REST, fall back to SOAP (default)
    rest - REST only; a failed probe raises instead of falling back
    soap - legacy SOAP only

Failures raise REST* exceptions over REST and SOAP* exceptions over SOAP
(both defined in errors).
"""
import base64
import functools
import logging
import os

from SOAPGeneric import SOAPGeneric
from SOAP.SessionModuleImpl import SessionModuleImpl
from REST.ProcessModuleImpl import ProcessModuleImpl as RESTProcessModuleImpl
from errors import RESTError, RESTTimeoutError

logger = logging.getLogger(__name__)

# Hosts we already warned about, so a large host group logs one line per host
soap_fallback_hosts = set()


def probeRESTModule(host : str, **kwargs):
    """
        Probes the host's agent for the REST API by opening a REST session.
        Returns a REST process module when available and None when the caller
        should fall back to SOAP.

        @param[in] host : The host whose agent we want to connect to.
    """
    transport = os.getenv("AGENT_TRANSPORT", "auto").lower()
    if transport == "soap":
        return None
    try:
        return RESTProcessModuleImpl(host, **kwargs)
    except RESTTimeoutError:
        # a reachable but unresponsive agent would stall the SOAP transport
        # just the same; surface it rather than doubling the wait
        raise
    except RESTError as error:
        if transport == "rest":
            raise
        if host not in soap_fallback_hosts:
            soap_fallback_hosts.add(host)
            logger.warning(f"agent REST API unavailable on {host} ({error}); falling back to SOAP")
        return None


def delegateToREST(method):
    """
        Routes a call to the REST twin when the host's agent supports REST,
        otherwise runs the original SOAP implementation.
    """
    @functools.wraps(method)
    def delegateToRESTWrapper(self, *args, **kwargs):
        if self._rest_module is not None:
            return getattr(self._rest_module, method.__name__)(*args, **kwargs)
        return method(self, *args, **kwargs)
    return delegateToRESTWrapper


class ProcessModuleImpl(SOAPGeneric):
    def __init__(self, host : str, **kwargs):
        self._host = host
        self._process_id = ""
        self._rest_module = None
        self._rest_module = probeRESTModule(host, **kwargs)
        if self._rest_module is not None:
            return
        self._session = SessionModuleImpl(self._host)
        self._session.open_session()
        super().__init__(host = self._host,
                         service_type = SOAPGeneric.SOAP_JAX_WS,
                         session = self._session,
                         interface = "ProcessModuleImpl",
                         namespace = "http://core.modules.agent.example.com/",
                         **kwargs)

    @property
    def host(self):
        return self._host

    @property
    def process_id(self):
        if self._rest_module is not None:
            return self._rest_module.process_id
        return self._process_id

    @property
    def session(self):
        if self._rest_module is not None:
            return self._rest_module.session
        return self._session

    def __del__(self):
        try:
            if getattr(self, "_rest_module", None) is not None:
                return
            if getattr(self, "_process_id", None):
                self.stop_process(self._process_id)
        except Exception:
            pass

    @delegateToREST
    def set_timeout(self, timeout : int):
        """
            Sets the request timeout used for calls to the agent.

            @param[in] timeout : Timeout in seconds.
        """
        super().set_timeout(timeout)

    @delegateToREST
    def start_script_process(self, code : str):
        """
            Connect to the remote agent to start a script on the host. Returns
            the id of the started process.

            @param[in] code : This is the script code you want to execute on the host.
        """
        endpoint = "startScriptProcess"
        response = self.call_method(method_name = endpoint,
                                    code = code)
        self._process_id = response["return"]
        return self._process_id

    @delegateToREST
    def stop_process(self, process_id : str):
        """
            Connect to the remote agent to stop a process and return the
            output it produced.

            @param[in] process_id : The id returned by the agent of the process
                                    we want to stop.
        """
        endpoint = "stopProcess"
        response = self.call_method(method_name = endpoint,
                                    processID = process_id,
                                    force = False)
        if process_id == self._process_id:
            self._process_id = None
        if response.get("return"):
            return base64.b64decode(response.get("return", "")).decode("utf-8")
        else:
            return ""
