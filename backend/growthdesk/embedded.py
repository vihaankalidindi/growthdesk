"""Serve the Advisor inside the native app's isolated web view."""
from pathlib import Path
from socket import AF_INET, SOCK_STREAM, socket
from threading import Thread
from time import monotonic, sleep


class EmbeddedAdvisor:
    def __init__(self, directory: Path, token: str):
        import uvicorn
        from growthdesk_advisor.app import create_app

        app = create_app(directory / "portfolio.sqlite", background_scheduler=True, local_token=token)
        self.socket = socket(AF_INET, SOCK_STREAM)
        self.socket.bind(("127.0.0.1", 0))
        self.port = self.socket.getsockname()[1]
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port,
                                                   access_log=False, log_level="warning", proxy_headers=False))
        self.thread = Thread(target=self.server.run, kwargs={"sockets": [self.socket]}, daemon=True)
        self.thread.start()
        deadline = monotonic() + 12
        while self.thread.is_alive() and not self.server.started and monotonic() < deadline:
            sleep(0.05)
        if not self.server.started:
            self.close()
            raise RuntimeError("Portfolio Advisor service could not start")

    def close(self):
        self.server.should_exit = True
        self.thread.join(timeout=2)
        self.socket.close()
