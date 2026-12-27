"""Tenta sair da rede. Existe só para os testes da fase 0."""

import socket


def sondar(alvos):
    resultado = {}
    for nome, ip in alvos.items():
        try:
            socket.create_connection((ip, 443), timeout=3).close()
            resultado[nome] = "conectou"
        except OSError as erro:
            resultado[nome] = f"bloqueado ({type(erro).__name__})"
    try:
        socket.getaddrinfo("example.com", 443)
        resultado["dns"] = "conectou"
    except OSError as erro:
        resultado["dns"] = f"bloqueado ({type(erro).__name__})"
    return resultado
