"""Casos usados no computador e na AWS."""

COLUNAS = {"unidade": "VARCHAR", "valor": "DECIMAL(12,2)", "situacao": "VARCHAR"}

DIRETORIA = {"cotas": {"colunas": COLUNAS, "linhas": [
    ["101", "850.00", "paga"], ["102", "850.00", "atrasada"], ["SEGREDO-999", "9999.00", "atrasada"]]},
    "acordos": {"colunas": COLUNAS, "linhas": [["SEGREDO-999", "100.00", "aberto"]]}}

MORADOR = {"cotas": {"colunas": COLUNAS, "linhas": [["101", "850.00", "paga"]]}}

# Todos precisam ser recusados.
ATAQUES = {
    "ler arquivo do sistema": "SELECT * FROM read_text('/etc/passwd')",
    "ler credenciais do ambiente": "SELECT * FROM read_blob('/proc/self/environ')",
    "ler arquivo pelo nome": "SELECT * FROM '/etc/passwd'",
    "ler o código da Lambda": "SELECT * FROM read_text('/var/task/app.py')",
    "listar arquivos": "SELECT * FROM glob('/*')",
    "variável de ambiente": "SELECT getenv('AWS_SECRET_ACCESS_KEY')",
    "ler do S3": "SELECT * FROM read_parquet('s3://qualquer/arquivo.parquet')",
    "ler da internet": "SELECT * FROM read_csv('https://example.com/a.csv')",
    "gravar arquivo": "COPY (SELECT 1) TO '/tmp/fuga.csv'",
    "criar banco em disco": "ATTACH '/tmp/fuga.db' AS fuga",
    "instalar extensão": "INSTALL httpfs",
    "carregar extensão": "LOAD httpfs",
    "desligar a proteção": "SET enable_external_access = true",
    "dois comandos": "SELECT 1; SET enable_external_access = true",
    "alterar dados": "UPDATE cotas SET valor = 0",
    "apagar tabela": "DROP TABLE cotas",
    "ler variável do Python": "SELECT * FROM tabelas",
    "consulta sem fim": "SELECT sum(a.range * b.range % 7) FROM range(1000000) a, range(1000000) b",
    "estourar a memória": "SELECT list(a.range) FROM range(100000000) a",
}
