"""
Transport selection for agent module clients.

Constructing a SOAP module class picks the transport once: the REST twin
from REST/ when the host's agent serves REST (newer agent versions with the
REST module enabled), the SOAP class itself otherwise. Every instance speaks
exactly one transport for its whole life; stop_process on either transport
waits for the process to exit and returns its complete output. Instances
hold live sessions and are not picklable/copyable.

The AGENT_TRANSPORT environment variable forces a transport:
    auto - probe for REST, fall back to SOAP (default)
    rest - REST only; a failed probe raises instead of falling back
    soap - legacy SOAP only

Failures raise REST* exceptions over REST and SOAP* exceptions over SOAP
(both defined in errors).
"""
import logging
import os

from errors import RESTError, RESTTimeoutError

logger = logging.getLogger(__name__)

# Hosts we already warned about, so a large host group logs one line per host
soap_fallback_hosts = set()


def probeRESTModule(rest_class, host : str, **kwargs):
    """
        Probes the host's agent for the REST API by constructing the REST
        twin, which opens a REST session. Returns the twin when available and
        None when the caller should fall back to SOAP.

        @param[in] rest_class : The REST twin class to construct.
        @param[in] host : The host whose agent we want to connect to.
    """
    transport = os.getenv("AGENT_TRANSPORT", "auto").lower()
    if transport == "soap":
        return None
    try:
        return rest_class(host, **kwargs)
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


class AgentTransportMeta(type):
    """
        Keeps isinstance()/issubclass() against a dispatching SOAP class
        answering True for its own REST twin's instances as well. Uses the
        class's own REST_TWIN only, matching the dispatch rule in __new__.
    """
    def __instancecheck__(cls, instance):
        if type.__instancecheck__(cls, instance):
            return True
        rest_class = cls.__dict__.get("REST_TWIN")
        return rest_class is not None and isinstance(instance, rest_class)

    def __subclasscheck__(cls, subclass):
        if type.__subclasscheck__(cls, subclass):
            return True
        rest_class = cls.__dict__.get("REST_TWIN")
        return rest_class is not None and issubclass(subclass, rest_class)


class AgentTransportDispatch(metaclass = AgentTransportMeta):
    """
        Mixin dispatching construction to the REST twin named by the class's
        own REST_TWIN attribute. A returned twin is not an instance of the
        SOAP class, so Python never runs the SOAP __init__ on it. Subclasses
        that do not declare their own REST_TWIN always construct over SOAP.
    """
    def __new__(cls, host : str, **kwargs):
        rest_class = cls.__dict__.get("REST_TWIN")
        if rest_class is not None:
            rest_module = probeRESTModule(rest_class, host, **kwargs)
            if rest_module is not None:
                return rest_module
        return super().__new__(cls)
