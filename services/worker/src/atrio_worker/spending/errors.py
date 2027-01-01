class StopRun(Exception):
    """Interrompe a execução inteira: não é falha do modelo e não pode virar nova tentativa."""


class AccessRefused(StopRun):
    """O serviço recusou a chave, o crédito ou o acesso."""


class ServiceFailed(Exception):
    """O serviço falhou nesta chamada. Não traz a mensagem original, que pode conter a chave."""
