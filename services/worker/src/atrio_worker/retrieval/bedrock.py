"""Ligação com o Cohere Embed v4 no Bedrock, com o acesso temporário da pessoa."""

import json
from math import isfinite, sumprod
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import (
    ClientError,
    CredentialRetrievalError,
    LoginError,
    NoCredentialsError,
    PartialCredentialsError,
    SSOError,
    TokenRetrievalError,
)

from atrio_worker.spending.calls import PaidRequest, Send, ServiceReply
from atrio_worker.spending.errors import AccessRefused

# O perfil `us.` deste modelo só é chamado daqui.
REGION = "us-east-2"
INPUT_TOKENS = "x-amzn-bedrock-input-token-count"
NO_ACCESS = (
    CredentialRetrievalError,
    LoginError,
    NoCredentialsError,
    PartialCredentialsError,
    SSOError,
    TokenRetrievalError,
)
EXPIRED = ("ExpiredToken", "ExpiredTokenException")


def connect() -> Send:
    """Confere o acesso antes da primeira chamada, para a falta de login não gastar uma reserva."""
    try:
        session: Any = boto3.Session()
        credentials = session.get_credentials()
        if credentials is None:
            raise NoCredentialsError
        credentials.get_frozen_credentials()
        # Cada tentativa precisa da sua reserva: a biblioteca não pode repetir.
        config = Config(retries={"total_max_attempts": 1})
        client = session.client("bedrock-runtime", region_name=REGION, config=config)
    except Exception as error:
        raise AccessRefused(
            f"Sem acesso à AWS ({type(error).__name__}). Entre com `aws login` e rode de novo."
        ) from None

    def send(request: PaidRequest) -> ServiceReply:
        try:
            response = client.invoke_model(
                modelId=request.model,
                body=json.dumps(request.body),
                contentType="application/json",
                accept="application/json",
            )
        except NO_ACCESS as error:
            raise AccessRefused from error
        except ClientError as error:
            details: Any = error.response
            status = details.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status in (401, 403) or details.get("Error", {}).get("Code") in EXPIRED:
                raise AccessRefused from error
            raise
        vectors = _vectors(json.loads(response["body"].read()), request)
        tokens = response["ResponseMetadata"]["HTTPHeaders"].get(INPUT_TOKENS, "")
        return ServiceReply(vectors, int(tokens) if tokens.isdecimal() else None)

    return send


def _vectors(reply: Any, request: PaidRequest) -> list[list[float]]:
    vectors: list[list[float]] = reply["embeddings"]
    # A documentação mostra os dois formatos.
    if isinstance(reply["embeddings"], dict):
        vectors = reply["embeddings"]["float"]
    size = request.body["output_dimension"]
    if len(vectors) != len(request.body["texts"]) or not all(
        len(vector) == size and isfinite(norm := sumprod(vector, vector)) and norm > 0 for vector in vectors
    ):
        raise ValueError
    return vectors
