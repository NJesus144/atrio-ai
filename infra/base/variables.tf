variable "regiao" {
  description = "Região onde os recursos do projeto podem existir."
  type        = string
  default     = "us-east-2"
}

# O GitHub identifica repositórios criados após 15/07/2026 por nome e número.
# O número não muda e não é reaproveitado, mesmo que o nome mude de dono.
variable "github_repo" {
  description = "Repositório no formato dono@id/nome@id."
  type        = string
  default     = "NJesus144@94402903/atrio-ai@1513711348"
}

variable "email_alerta" {
  description = "E-mail dos alertas de gasto. Vazio desliga os alertas."
  type        = string
  default     = ""
  sensitive   = true
}

variable "limite_alerta_usd" {
  description = "Valor mensal usado nos alertas. Avisa, mas não bloqueia."
  type        = number
  default     = 10
}
