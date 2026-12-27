import socket

import pytest
from pytest_socket import SocketBlockedError

from atrio_worker.config import load_config


def test_reads_the_environment() -> None:
    assert load_config({"ATRIO_ENVIRONMENT": "local"}).environment == "local"


@pytest.mark.parametrize("env", [{}, {"ATRIO_ENVIRONMENT": "production"}])
def test_refuses_to_start_without_a_known_environment(env: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="ATRIO_ENVIRONMENT"):
        load_config(env)


def test_tests_cannot_reach_the_network() -> None:
    with pytest.raises(SocketBlockedError):
        socket.create_connection(("192.0.2.1", 443), timeout=1)
