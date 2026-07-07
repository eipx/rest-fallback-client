import logging

from RESTGeneric import RESTGeneric
from errors import RESTResponseError

logger = logging.getLogger(__name__)


class SessionModuleImpl(RESTGeneric):
    def __init__(self, host : str, **kwargs):
        super().__init__(host = host, **kwargs)

    def __del__(self):
        try:
            self.close_session()
        except Exception:
            pass

    def open_session(self):
        """
            Connect to the remote agent over REST to create a session and
            return the session id. The session token is kept for subsequent
            calls to the agent.
        """
        response = self.call_endpoint(method = "POST",
                                      path   = "/sessions")
        session_token = (response or {}).get("sessionToken")
        if not session_token:
            raise RESTResponseError(None,
                                    "openSession response did not include a sessionToken",
                                    f"{self.base_url}/sessions")
        self._session_token = session_token
        self._session_id = response.get("sessionId")
        logger.debug(f"agent REST session: {self._session_id}")
        return self._session_id

    def close_session(self):
        """
            Closes the agent session
        """
        if "_session_token" in self.__dict__ and self._session_token:
            try:
                self.call_endpoint(method = "DELETE",
                                   path   = f"/sessions/{self._session_token}")
            except RESTResponseError as error:
                # already gone: the agent sweeps idle sessions server-side
                if error.status_code != 404:
                    raise
            self._session_token = None
            self._session_id = None

    @property
    def session_id(self):
        return getattr(self, "_session_id", None)

    @property
    def session_token(self):
        return getattr(self, "_session_token", None)

    @property
    def host(self):
        return self._host
