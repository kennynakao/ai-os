"""Container-only bootstrap. The normal Mac and Linux services stay on loopback."""
from pathlib import Path
import os

from system import __main__ as server, instance, providers
from system.store import Store


class ContainerServer(server.WorkspaceServer):
    def server_bind(self):
        # Docker maps the isolated bridge to an ephemeral *Mac loopback* port.
        self.server_address = ("0.0.0.0", self.server_address[1])
        super().server_bind()


def seed(home):
    """Never recreate the starter note after someone has deleted it."""
    with instance.Lease(home, 8765):
        if not (Path(home) / "workspace.sqlite3").exists():
            store = Store(home)
            try:
                store.upload("Welcome to AI OS.md", (
                    "# Your example workspace\n\n"
                    "Aster is the name of our example project.\n"
                    "The next milestone is a Friday demo of offline search.\n\n"
                    "Press Command-K and search for Aster. Open this note in Data map, "
                    "or attach it to a chat and choose File search to find Friday.\n"
                    "This workspace lives in Docker. Your Mac files and sign-ins stay on the Mac.\n"
                ))
            finally:
                store.retire()


if __name__ == "__main__":
    os.umask(0o077)
    home = os.environ["AIOS_HOME"]
    seed(home)
    providers._OLLAMA = "http://host.docker.internal:11434/api/"
    server.serve(8765, home, server_type=ContainerServer)
