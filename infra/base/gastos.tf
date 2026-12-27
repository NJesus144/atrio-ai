# Avisa por e-mail. Não bloqueia o gasto e pode chegar com horas de atraso.
resource "aws_budgets_budget" "mensal" {
  count = nonsensitive(var.email_alerta != "") ? 1 : 0

  name         = "atrio-base-mensal"
  budget_type  = "COST"
  limit_amount = tostring(var.limite_alerta_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  dynamic "notification" {
    for_each = [50, 80, 100]

    content {
      comparison_operator        = "GREATER_THAN"
      notification_type          = "ACTUAL"
      threshold                  = notification.value
      threshold_type             = "PERCENTAGE"
      subscriber_email_addresses = [var.email_alerta]
    }
  }
}
