import socket
from pathlib import Path

import pytest
from pytest_socket import SocketBlockedError

from atrio_worker.config import load_config


def test_reads_the_environment() -> None:
    assert load_config({"ATRIO_ENVIRONMENT": "local"}).environment == "local"


@pytest.mark.parametrize("env", [{}, {"ATRIO_ENVIRONMENT": "production"}])
def test_refuses_to_start_without_a_known_environment(env: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="ATRIO_ENVIRONMENT"):
        load_config(env)


def test_reads_the_chunk_size_limit() -> None:
    env = {"ATRIO_ENVIRONMENT": "local"}
    assert load_config(env).max_chunk_chars == 2000
    assert load_config({**env, "ATRIO_MAX_CHUNK_CHARS": "500"}).max_chunk_chars == 500


@pytest.mark.parametrize("value", ["0", "-1", "muito"])
def test_refuses_an_invalid_chunk_size_limit(value: str) -> None:
    with pytest.raises(ValueError, match="ATRIO_MAX_CHUNK_CHARS"):
        load_config({"ATRIO_ENVIRONMENT": "local", "ATRIO_MAX_CHUNK_CHARS": value})


def test_reads_the_limits_of_the_answer() -> None:
    env = {
        "ATRIO_ENVIRONMENT": "local",
        "ATRIO_MAX_MATERIAL_CHARS": "900",
        "ATRIO_MAX_ANSWER_CHARS": "300",
        "ATRIO_MAX_MODEL_CALLS": "1",
        "ATRIO_MAX_OUTPUT_TOKENS": "500",
    }
    config = load_config(env)
    assert (config.max_material_chars, config.max_answer_chars, config.max_model_calls) == (900, 300, 1)
    assert (config.max_output_tokens, load_config({"ATRIO_ENVIRONMENT": "local"}).max_output_tokens) == (
        500,
        8000,
    )


@pytest.mark.parametrize("value", ["0", "3"])
def test_refuses_more_than_two_model_calls(value: str) -> None:
    with pytest.raises(ValueError, match="ATRIO_MAX_MODEL_CALLS"):
        load_config({"ATRIO_ENVIRONMENT": "local", "ATRIO_MAX_MODEL_CALLS": value})


def test_the_paths_can_be_changed_in_the_configuration() -> None:
    config = load_config({"ATRIO_ENVIRONMENT": "local"})
    assert (str(config.data_folder), str(config.keys_file)) == (
        "~/.local/share/atrio-ai",
        "~/.config/atrio-ai/keys.env",
    )
    env = {"ATRIO_ENVIRONMENT": "local", "ATRIO_DATA_FOLDER": "/a", "ATRIO_KEYS_FILE": "/b"}
    assert (load_config(env).data_folder, load_config(env).keys_file) == (Path("/a"), Path("/b"))


def test_tests_cannot_reach_the_network() -> None:
    with pytest.raises(SocketBlockedError):
        socket.create_connection(("192.0.2.1", 443), timeout=1)
