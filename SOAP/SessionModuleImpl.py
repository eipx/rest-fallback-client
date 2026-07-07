"""
Interface stub for the legacy SOAP session module (implementation elided).

The real module opens a cookie-based session against the agent's SOAP
endpoint at construction time and closes it on garbage collection.
"""


class SessionModuleImpl:
    def __init__(self, host : str, **kwargs):
        raise NotImplementedError("legacy SOAP transport elided from this snapshot")

    def open_session(self):
        raise NotImplementedError

    def close_session(self):
        raise NotImplementedError

    @property
    def session_id(self):
        raise NotImplementedError
