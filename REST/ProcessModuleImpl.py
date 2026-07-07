import base64
import time

from RESTGeneric import RESTGeneric
from REST.SessionModuleImpl import SessionModuleImpl
from errors import RESTResponseError, RESTTimeoutError


def encodeToken(identifier : str):
    """
        Encodes a raw agent id into the URL-safe token embedded in REST paths.
        Mirror of the server's token encoding (base64url without padding), so
        that a process started elsewhere can still be addressed by its id.

        @param[in] identifier : The raw id to encode.
    """
    return base64.urlsafe_b64encode(identifier.encode("utf-8")).decode("ascii").rstrip("=")


class ProcessModuleImpl(RESTGeneric):
    # Poll cadence used while waiting for a process to finish
    POLL_INITIAL_DELAY = 0.1
    POLL_MAX_DELAY = 1.0

    def __init__(self, host : str, **kwargs):
        self._process_id = ""
        self._process_tokens = {}
        super().__init__(host = host, **kwargs)
        self._session = SessionModuleImpl(host, **kwargs)
        self._session.open_session()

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
        # force-stop: a destructor must not block on process completion, and
        # the agent force-kills the session's processes when the session closes
        for process_id in list(getattr(self, "_process_tokens", ()) or ()):
            try:
                self.stop_process(process_id, force = True)
            except Exception:
                pass

    def start_script_process(self, code : str, user_name : str = None):
        """
            Connect to the remote agent to start a script on the host. Returns
            the id of the started process.

            @param[in] code : This is the script code you want to execute on the host.
            @param[in] user_name : Optional user as which to evaluate the code.
        """
        body = {"code" : code}
        if user_name:
            body["userName"] = user_name
        response = self.call_endpoint(method = "POST",
                                      path   = f"{self._processes_path}/script",
                                      body   = body)
        process_id = (response or {}).get("processId")
        process_token = (response or {}).get("processToken")
        if not process_id or not process_token:
            raise RESTResponseError(None,
                                    "startScriptProcess response did not include a process id/token",
                                    f"{self.base_url}{self._processes_path}/script")
        self._process_tokens[process_id] = process_token
        self._process_id = process_id
        return process_id

    def stop_process(self, process_id : str, force : bool = False):
        """
            Connect to the remote agent to stop a process and return the
            output it produced. Matches the legacy SOAP stopProcess semantics:
            the agent reads the process's stdout pipe only when asked, so
            unless forced we drain the output while waiting for the process
            to finish (a process writing more than the pipe buffer would
            otherwise block on write and never exit), then collect the
            remainder.

            @param[in] process_id : The id returned by the agent of the process
                                    we want to stop.
            @param[in] force : Terminate immediately without collecting output.
        """
        if not process_id:
            # the legacy SOAP stopProcess answered an empty id with an empty
            # result
            return ""
        token = self._process_tokens.get(process_id) or encodeToken(process_id)
        process_path = f"{self._processes_path}/{token}"
        output = ""
        try:
            if not force:
                deadline = time.monotonic() + self.timeout
                output = self._drain_until_exit(process_path, deadline)
                # the process is dead here, so this read blocks to EOF and
                # returns everything that was still in flight; the drain has
                # kept the remainder small, so a modest floor suffices even
                # with the deadline spent
                response = self.call_endpoint(method  = "GET",
                                              path    = f"{process_path}/output",
                                              timeout = max(10, int(deadline - time.monotonic())))
                output += (response or {}).get("output") or ""
            self.call_endpoint(method = "DELETE",
                               path   = process_path,
                               params = {"force" : "true"})
        except RESTResponseError as error:
            # the legacy SOAP stopProcess answered an unknown or
            # already-reaped process id with an empty result, not an error
            if error.status_code != 404:
                raise
        self._process_tokens.pop(process_id, None)
        if process_id == self._process_id:
            self._process_id = None
        return output

    def _drain_until_exit(self, process_path : str, deadline : float):
        """
            Polls the agent until the process is no longer running, draining
            its buffered output on every pass, and returns the drained output.
            The drain is what mirrors the blocking read of the legacy SOAP
            stopProcess: the agent has no reader thread, so without it a
            process filling the stdout pipe would block on write forever.
            Polling also refreshes the process/session idle timers in the
            agent.

            @param[in] process_path : REST path of the process resource.
            @param[in] deadline : Monotonic time after which we stop waiting.
        """
        chunks = []
        delay = self.POLL_INITIAL_DELAY
        while True:
            # cap each call by the remaining budget so a hung agent cannot
            # stall a single read past the caller's deadline
            remaining = max(1, int(deadline - time.monotonic()))
            response = self.call_endpoint(method  = "GET",
                                          path    = process_path,
                                          timeout = remaining)
            if (response or {}).get("status") != "running":
                return "".join(chunks)
            # non-blocking readAvailable on the agent's side while running
            response = self.call_endpoint(method  = "GET",
                                          path    = f"{process_path}/output",
                                          timeout = remaining)
            chunks.append((response or {}).get("output") or "")
            if time.monotonic() >= deadline:
                raise RESTTimeoutError(self.timeout, f"stopProcess {process_path}")
            time.sleep(min(delay, max(0.0, deadline - time.monotonic())))
            delay = min(delay * 2, self.POLL_MAX_DELAY)

    @property
    def _processes_path(self):
        return f"/sessions/{self._session.session_token}/processes"
