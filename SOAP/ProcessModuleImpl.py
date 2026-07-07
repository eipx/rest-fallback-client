"""
Client for the remote agent's process interface.

Constructing ProcessModuleImpl hands back the REST twin from
REST.ProcessModuleImpl when the host's agent serves REST (newer agent
versions with the REST module enabled), or an instance of this pure-SOAP
class otherwise, so that hosts which have not taken the newest agent keep
working unchanged. Transport policy, including the AGENT_TRANSPORT
environment variable (auto/rest/soap), lives in Transport.
"""
import base64

from SOAPGeneric import SOAPGeneric
from SOAP.SessionModuleImpl import SessionModuleImpl
from REST.ProcessModuleImpl import ProcessModuleImpl as RESTProcessModuleImpl
from Transport import AgentTransportDispatch


class ProcessModuleImpl(AgentTransportDispatch, SOAPGeneric):
    # Constructing this class hands back the REST twin when the host's agent
    # serves REST; instances of this class itself are always pure SOAP.
    REST_TWIN = RESTProcessModuleImpl

    def __init__(self, host : str, **kwargs):
        self._host = host
        self._process_id = ""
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
        return self._process_id

    @property
    def session(self):
        return self._session

    def __del__(self):
        try:
            if getattr(self, "_process_id", None):
                self.stop_process(self._process_id)
        except Exception:
            pass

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
