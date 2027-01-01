"""
A Neo4j testcontainer that ends with nobody to remove it leaves nothing on the disk.

The Neo4j image declares two volumes, and a container removed without them leaves
them behind, unlabelled. ``bounded_neo4j_container()`` has the daemon remove the
container when its main process ends; this reads, on a real daemon, that the
volumes go with it.
"""

import contextlib
import time

from docker.errors import NotFound  # type: ignore[import-untyped]
from testcontainers.core.container import DockerContainer

from tests.integration._container_lifecycle import bounded_neo4j_container

REMOVAL_TIMEOUT_S = 15.0


def test_an_ended_container_takes_its_volumes_with_it() -> None:
    container = bounded_neo4j_container()
    # No server is needed: the image's volumes exist for any command, and the base
    # class's start() skips the wait for one.
    container.with_command(["sleep", "60"])
    DockerContainer.start(container)
    wrapped = container.get_wrapped_container()
    client = container.get_docker_client().client
    wrapped.reload()
    volumes = [mount["Name"] for mount in wrapped.attrs["Mounts"] if mount["Type"] == "volume"]
    try:
        assert len(volumes) == 2, "the image's /data and /logs"
        wrapped.kill()

        left = volumes
        deadline = time.monotonic() + REMOVAL_TIMEOUT_S
        while left and time.monotonic() < deadline:
            time.sleep(0.2)
            left = [name for name in volumes if _volume_exists(client, name)]
        assert left == []
    finally:
        with contextlib.suppress(NotFound):  # the daemon removed it, which is the point
            wrapped.remove(force=True, v=True)
        client.close()


def _volume_exists(client, name: str) -> bool:
    try:
        client.volumes.get(name)
    except NotFound:
        return False
    return True
