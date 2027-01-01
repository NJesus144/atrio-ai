import json
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from botocore.awsrequest import AWSPreparedRequest, AWSResponse
from botocore.exceptions import (
    EndpointConnectionError,
    LoginRefreshRequired,
    NoCredentialsError,
    UnauthorizedSSOTokenError,
)
from botocore.httpsession import URLLib3Session
from fake_vectors import embed

from atrio_worker.config import Config
from atrio_worker.retrieval.bedrock import connect
from atrio_worker.retrieval.vectors import InputType, VectorStore, missing_requests
from atrio_worker.spending.calls import PaidCalls
from atrio_worker.spending.errors import AccessRefused, ServiceFailed
from atrio_worker.spending.prices import PRICES, Budget

TEXTS = ["a", "b"]
VECTORS = [embed(text) for text in TEXTS]


class Network:
    """Fica no lugar da rede, abaixo do boto3, e conta as tentativas."""

    def __init__(self) -> None:
        self.requests: list[AWSPreparedRequest] = []
        self.status = 200
        self.headers = {"x-amzn-bedrock-input-token-count": "7"}
        self.body: Any = {"embeddings": {"float": VECTORS}}
        self.error: Exception | None = None

    def send(self, request: AWSPreparedRequest) -> AWSResponse:
        self.requests.append(request)
        if self.error:
            raise self.error
        raw = BytesIO(json.dumps(self.body).encode())
        raw.stream = lambda: iter([raw.read()])  # type: ignore[attr-defined]
        url: Any = request.url  # pyright: ignore[reportUnknownMemberType]
        return AWSResponse(url, self.status, self.headers, raw)


@pytest.fixture(autouse=True)
def aws_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Nenhum teste lê a pasta `~/.aws` de verdade."""
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_BEARER_TOKEN_BEDROCK"):
        monkeypatch.delenv(name, raising=False)
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.setenv(name, "valor-falso")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "credentials"))
    monkeypatch.setenv("AWS_LOGIN_CACHE_DIRECTORY", str(tmp_path / "login"))
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("AWS_MAX_ATTEMPTS", "5")
    return tmp_path


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> Network:
    network = Network()

    def send(_: URLLib3Session, request: AWSPreparedRequest) -> AWSResponse:
        return network.send(request)

    monkeypatch.setattr(URLLib3Session, "send", send)
    return network


@pytest.fixture
def calls(tmp_path: Path) -> PaidCalls:
    return PaidCalls(Config("local", data_folder=tmp_path / "data"), paid=True)


def ask(calls: PaidCalls, tmp_path: Path) -> Any:
    [request] = missing_requests(VectorStore(tmp_path / "data"), TEXTS, InputType.DOCUMENT)
    return calls.call(request, connect()).body


def test_calls_the_model_in_ohio_and_reads_the_tokens(
    network: Network, calls: PaidCalls, tmp_path: Path
) -> None:
    assert ask(calls, tmp_path) == VECTORS
    [request] = network.requests
    assert request.url == (
        "https://bedrock-runtime.us-east-2.amazonaws.com/model/us.cohere.embed-v4%3A0/invoke"
    )
    body: Any = request.body
    assert json.loads(body)["texts"] == TEXTS
    assert calls.spent(Budget.ANSWERS) == PRICES["us.cohere.embed-v4:0"].cost(7, 0)


def test_accepts_the_other_format_and_a_reply_without_tokens(
    network: Network, calls: PaidCalls, tmp_path: Path
) -> None:
    network.headers, network.body = {}, {"embeddings": VECTORS}
    [request] = missing_requests(VectorStore(tmp_path / "data"), TEXTS, InputType.DOCUMENT)
    assert ask(calls, tmp_path) == VECTORS
    # Sem a contagem, vale a reserva.
    assert calls.spent(Budget.ANSWERS) == calls.max_cost(request)


@pytest.mark.parametrize(
    "vectors", [VECTORS[:1], [[1.0], [1.0]], [[0.0] * 1536] * 2, [[float("nan")] * 1536] * 2]
)
def test_a_wrong_vector_is_refused_and_not_saved(
    network: Network, calls: PaidCalls, tmp_path: Path, vectors: list[list[float]]
) -> None:
    network.body = {"embeddings": vectors}
    with pytest.raises(ServiceFailed):
        ask(calls, tmp_path)
    assert not list((tmp_path / "data" / "replies").glob("*.json"))


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, None),
        (429, None),
        (500, None),
        (503, None),
        (200, EndpointConnectionError(endpoint_url="https://example.com")),
    ],
)
def test_a_failure_is_tried_only_once(
    network: Network, calls: PaidCalls, tmp_path: Path, status: int, error: Exception | None
) -> None:
    network.status, network.body, network.error = status, {"message": "falha"}, error
    with pytest.raises(ServiceFailed):
        ask(calls, tmp_path)
    assert len(network.requests) == 1


@pytest.mark.parametrize(
    ("status", "code"),
    [(403, "AccessDeniedException"), (401, "Outro"), (403, "Outro"), (400, "ExpiredTokenException")],
)
def test_a_refused_or_expired_access_stops_everything(
    network: Network, calls: PaidCalls, tmp_path: Path, status: int, code: str
) -> None:
    network.status, network.body = status, {"message": "negado"}
    network.headers = {"x-amzn-errortype": code}
    with pytest.raises(AccessRefused):
        ask(calls, tmp_path)
    assert len(network.requests) == 1


@pytest.mark.parametrize("error", [LoginRefreshRequired(), NoCredentialsError(), UnauthorizedSSOTokenError()])
def test_a_login_that_ends_during_the_run_stops_everything(
    network: Network, calls: PaidCalls, tmp_path: Path, error: Exception
) -> None:
    network.error = error
    with pytest.raises(AccessRefused):
        ask(calls, tmp_path)


@pytest.mark.parametrize(
    ("profile", "error"),
    [("", "NoCredentialsError"), ("[default]\nlogin_session = teste\n", "LoginTokenLoadError")],
)
def test_without_a_login_nothing_is_reserved(
    aws_folder: Path,
    network: Network,
    calls: PaidCalls,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
    error: str,
) -> None:
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(name)
    (aws_folder / "config").write_text(profile, encoding="utf-8")
    with pytest.raises(AccessRefused, match=rf"{error}.*aws login"):
        ask(calls, aws_folder)
    assert not network.requests and calls.spent(Budget.ANSWERS) == 0
